import React, { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { fetchMarketMoments, fetchMarketProducts, MarketMomentsResponse, MarketProduct } from '../../services/api_v1';
import CascadeSelect from '../common/CascadeSelect';
import { marketProductsToCascade } from '../../utils/marketCascade';
import { seriesColor, seriesDash } from '../../utils/brand';

const COLORS = [0, 1, 2, 3, 4, 5, 6, 7].map((i) => seriesColor(i));
const MOMENTS: { key: 'm1' | 'm2' | 'm3' | 'm4'; label: string; hint: string }[] = [
  { key: 'm1', label: '1阶 均值', hint: '滚动对数收益均值 ×252' },
  { key: 'm2', label: '2阶 波动', hint: '滚动标准差 ×√252' },
  { key: 'm3', label: '3阶 偏度', hint: '滚动偏度' },
  { key: 'm4', label: '4阶 峰度', hint: '滚动超额峰度' },
];

const DEFAULT_IDS = ['IO', 'HSI', 'ES', 'AAPL', 'AU', 'GC'];
const WINDOW_OPTS: { w: number; label: string }[] = [
  { w: 21, label: '1M' },
  { w: 63, label: '3M' },
  { w: 126, label: '半年' },
  { w: 252, label: '1年' },
  { w: 504, label: '2年' },
  { w: 756, label: '3年' },
];

const fmt = (v: number | null | undefined, d = 3) =>
  v == null || !Number.isFinite(v) ? '—' : v.toFixed(d);

const MomentsView: React.FC = () => {
  const [catalog, setCatalog] = useState<MarketProduct[]>([]);
  const [selected, setSelected] = useState<string[]>(DEFAULT_IDS);
  const [candidate, setCandidate] = useState('IO');
  const [window, setWindow] = useState(63);
  const [data, setData] = useState<MarketMomentsResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const ac = new AbortController();
    fetchMarketProducts(ac.signal)
      .then((d) => {
        const rows = (d.products || []).filter((p) => p.available && p.caps?.moments);
        setCatalog(rows);
        setSelected((prev) => {
          const keep = prev.filter((id) => rows.some((p) => p.id === id));
          return keep.length ? keep : rows.slice(0, 6).map((p) => p.id);
        });
      })
      .catch(() => setCatalog([]));
    return () => ac.abort();
  }, []);

  useEffect(() => {
    if (!selected.length) return;
    const ac = new AbortController();
    setLoading(true);
    setErr(null);
    fetchMarketMoments(selected, window, ac.signal)
      .then((d) => {
        if (!ac.signal.aborted) setData(d);
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setErr(String(e));
        setData(null);
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, [selected, window]);

  const cascadeItems = useMemo(() => marketProductsToCascade(catalog, 'moments'), [catalog]);

  const toggle = (id: string) => {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const histCharts = useMemo(() => {
    const series = data?.series ?? [];
    return MOMENTS.map((m) => {
      const mids = new Set<number>();
      for (const s of series) {
        for (const b of s.hist[m.key] || []) mids.add(Number(b.mid.toFixed(6)));
      }
      const xs = [...mids].sort((a, b) => a - b);
      const rows = xs.map((x) => {
        const row: Record<string, number | string> = { x: Number(x.toFixed(4)), label: x.toFixed(3) };
        for (const s of series) {
          const hit = (s.hist[m.key] || []).find((b) => Math.abs(b.mid - x) < 1e-6);
          row[s.id] = hit ? hit.count : 0;
        }
        return row;
      });
      return { ...m, rows };
    });
  }, [data]);

  const pathCharts = useMemo(() => {
    const series = data?.series ?? [];
    return MOMENTS.map((m) => {
      const dates = new Set<string>();
      const maps = series.map((s) => {
        const mp = new Map<string, number>();
        for (const p of s.path) {
          dates.add(p.d);
          mp.set(p.d, p[m.key]);
        }
        return { id: s.id, mp };
      });
      const rows = [...dates].sort().map((d) => {
        const row: Record<string, string | number | null> = { d: d.slice(2) };
        for (const s of maps) row[s.id] = s.mp.has(d) ? s.mp.get(d)! : null;
        return row;
      });
      return { ...m, rows };
    });
  }, [data]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-[#000066]">Return Moments</h3>
          <p className="text-[11px] text-slate-500 max-w-3xl">
            各市场对数收益的滚动 1–4 阶矩分布：均值、波动、偏度、超额峰度。价格来自库内期货近月收盘或现货/相关面板。
          </p>
        </div>
        <div className="flex flex-wrap gap-1 bg-slate-100 p-1 rounded-lg">
          {WINDOW_OPTS.map(({ w, label }) => (
            <button
              key={w}
              type="button"
              onClick={() => setWindow(w)}
              className={`px-2.5 py-1 text-[11px] font-bold rounded-md ${
                window === w ? 'bg-white text-[#000066] shadow' : 'text-slate-500'
              }`}
            >
              {label}
              <span className="ml-1 font-mono text-[9px] opacity-70">{w}D</span>
            </button>
          ))}
        </div>
      </div>

      <div className="bg-white border border-slate-200 rounded-lg p-3 flex flex-wrap items-end gap-3">
        <CascadeSelect
          label="品种"
          items={cascadeItems}
          value={candidate}
          onChange={setCandidate}
        />
        <button
          type="button"
          onClick={() => {
            if (candidate && !selected.includes(candidate)) setSelected((prev) => [...prev, candidate]);
          }}
          className="px-3 py-1.5 text-xs font-bold rounded bg-[#000066] text-white"
        >
          加入对比
        </button>
        <div className="flex flex-wrap gap-1">
          {selected.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => toggle(id)}
              className="px-2 py-1 text-[10px] font-bold rounded border bg-[#000066] text-white border-[#000066]"
              title="移出对比"
            >
              {id} ×
            </button>
          ))}
        </div>
      </div>

      {loading && <div className="text-xs text-slate-400 py-8 text-center">Computing rolling moments…</div>}
      {err && <div className="text-xs text-[#D20A10] bg-[#D20A10]/10 border border-[#D20A10]/20 rounded-lg px-3 py-2">{err}</div>}

      {data && !loading && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
            {(data.series || []).map((s, i) => (
              <div key={s.id} className="bg-white border border-slate-200 rounded-lg px-3 py-2">
                <div className="text-[10px] font-bold" style={{ color: COLORS[i % COLORS.length] }}>
                  {s.id} · {s.asof}
                </div>
                <div className="text-[10px] text-slate-500 font-mono mt-1">
                  μ {s.current.m1.toFixed(3)} · σ {s.current.m2.toFixed(3)} · sk {s.current.m3.toFixed(2)} · ku{' '}
                  {s.current.m4.toFixed(2)}
                </div>
                <div className="text-[9px] text-slate-400 font-mono mt-0.5">
                  n={s.n} · {s.source}
                </div>
              </div>
            ))}
          </div>

          {!!data.skipped?.length && (
            <div className="text-[10px] text-[#000066] bg-[#FFF100]/40 border border-[#000066]/20 rounded-lg px-3 py-2">
              样本不足未画出：{data.skipped.map((x) => `${x.id}（${x.reason}）`).join('、')}
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {histCharts.map((m) => (
              <div key={m.key} className="bg-white border border-slate-200 rounded-lg p-3">
                <div className="text-xs font-bold text-[#000066]">{m.label} 分布</div>
                <div className="text-[10px] text-slate-400 mb-2">{m.hint}</div>
                <div className="h-[220px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={m.rows} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="label" tick={{ fontSize: 9 }} interval="preserveStartEnd" />
                      <YAxis tick={{ fontSize: 9 }} />
                      <Tooltip contentStyle={{ fontSize: 10 }} />
                      <Legend wrapperStyle={{ fontSize: 10 }} />
                      {(data.series || []).map((s, i) => (
                        <Bar key={s.id} dataKey={s.id} fill={COLORS[i % COLORS.length]} fillOpacity={0.55} />
                      ))}
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <div className="overflow-auto mt-2">
                  <table className="w-full text-[9px] font-mono">
                    <thead className="text-slate-400">
                      <tr>
                        <th className="text-left py-0.5">市场</th>
                        <th className="text-right">当前</th>
                        <th className="text-right">分位</th>
                        <th className="text-right">z</th>
                        <th className="text-right">均值</th>
                        <th className="text-right">中位</th>
                        <th className="text-right">σ</th>
                        <th className="text-right">P10</th>
                        <th className="text-right">P90</th>
                        <th className="text-right">最小</th>
                        <th className="text-right">最大</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.series || []).map((s, i) => {
                        const st = s.stats?.[m.key];
                        return (
                          <tr key={s.id} className="border-t border-slate-100">
                            <td className="py-0.5 font-bold" style={{ color: COLORS[i % COLORS.length] }}>{s.id}</td>
                            <td className="text-right">{fmt(st?.current ?? s.current[m.key])}</td>
                            <td className="text-right">{st?.current_pct == null ? '—' : `${st.current_pct.toFixed(1)}%`}</td>
                            <td className="text-right">{fmt(st?.current_z, 2)}</td>
                            <td className="text-right">{fmt(st?.mean)}</td>
                            <td className="text-right">{fmt(st?.median)}</td>
                            <td className="text-right">{fmt(st?.std)}</td>
                            <td className="text-right">{fmt(st?.p10)}</td>
                            <td className="text-right">{fmt(st?.p90)}</td>
                            <td className="text-right">{fmt(st?.min)}</td>
                            <td className="text-right">{fmt(st?.max)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {pathCharts.map((m) => (
              <div key={`ts-${m.key}`} className="bg-white border border-slate-200 rounded-lg p-3">
                <div className="text-xs font-bold text-[#000066]">{m.label} 时序</div>
                <div className="h-[200px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={m.rows} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={24} />
                      <YAxis tick={{ fontSize: 9 }} />
                      <Tooltip contentStyle={{ fontSize: 10 }} />
                      <Legend wrapperStyle={{ fontSize: 10 }} />
                      {(data.series || []).map((s, i) => (
                        <Line
                          key={s.id}
                          type="monotone"
                          dataKey={s.id}
                          stroke={seriesColor(i)}
                          strokeDasharray={seriesDash(i)}
                          dot={false}
                          strokeWidth={1.4}
                          connectNulls
                        />
                      ))}
                      {(data.series || []).length === 1 && data.series[0].stats?.[m.key]?.median != null && (
                        <ReferenceLine
                          y={data.series[0].stats[m.key].median}
                          stroke="#94a3b8"
                          strokeDasharray="4 3"
                          label={{ value: '中位', fontSize: 9, fill: '#64748b' }}
                        />
                      )}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
};

export default MomentsView;
