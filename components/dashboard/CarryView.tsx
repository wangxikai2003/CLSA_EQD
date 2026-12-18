/**
 * Carry research tab — listed futures implied / realised roll yield.
 * Intentionally does NOT import fetchSynthTenors or any continuous/c1 helpers.
 *
 * Hero view is the F-rank cross-section (F1, F2, F3, …). Implied vs Realised,
 * momentum, heatmap, and the historical focus series are all read off that
 * same rank slice.
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip,
  Legend, ResponsiveContainer, ReferenceLine, Cell, Area, ComposedChart,
} from 'recharts';
import { Layers, TrendingUp } from 'lucide-react';
import {
  fetchCarryUniverse, fetchCarryCurve, fetchCarryPanel,
  CarryMode, CarryInstrument, CarryPoint, CarryPanelResponse, CarryCurveResponse,
} from '../../services/api_v1/carry';
import ChartZoomFrame from './ChartZoomFrame';
import { useSyncAgentContext } from '../../hooks/useSyncAgentContext';

const NAVY = '#000066';
const GOLD = '#EAB308';
const RED = '#E20000';
const MUTED = '#94a3b8';
const GRID = '#e2e8f0';
const SERIES = [NAVY, GOLD, RED, '#1d4ed8', '#713F12', '#7F1D1D'];

const selectClass =
  'border border-slate-200 rounded-md px-2 py-1 text-xs bg-slate-50 text-[#000066] font-bold focus:outline-none focus:ring-2 focus:ring-[#000066]';

const RANK_FOCUS = ['F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8'];

function pct(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

function todayISO(): string {
  return new Date().toISOString().slice(0, 10);
}

function monthsAgoISO(n: number): string {
  const d = new Date();
  d.setMonth(d.getMonth() - n);
  return d.toISOString().slice(0, 10);
}

function rankNum(label: string): number {
  return Number(String(label).replace(/\D/g, '')) || 0;
}

function pairLabel(p: CarryPoint, mode: CarryMode): string {
  if (mode === 'consecutive') {
    if (p.rank <= 1 || (p.flags || []).includes('anchor')) return `${p.rank_label} · front (no prior)`;
    return `F${p.rank - 1}→${p.rank_label}`;
  }
  if ((p.flags || []).includes('anchor')) return `${p.rank_label} · anchor`;
  return p.ref_contract ? `anchor→${p.rank_label}` : p.rank_label;
}

const Seg: React.FC<{
  options: { id: string; label: string }[];
  value: string;
  onChange: (id: string) => void;
}> = ({ options, value, onChange }) => (
  <div className="inline-flex rounded-full border border-slate-200 bg-slate-50 p-0.5">
    {options.map((o) => (
      <button
        key={o.id}
        type="button"
        onClick={() => onChange(o.id)}
        className={`text-[10px] font-bold px-2.5 py-1 rounded-full transition ${
          value === o.id
            ? 'bg-[#000066] text-white'
            : 'text-slate-500 hover:text-[#000066]'
        }`}
      >
        {o.label}
      </button>
    ))}
  </div>
);

const Kpi: React.FC<{ label: string; value: string; hint?: string }> = ({ label, value, hint }) => (
  <div className="bg-white border border-slate-200 rounded-lg px-3 py-2 shadow-sm min-w-[120px]">
    <div className="text-[10px] uppercase tracking-wide text-slate-500 font-bold">{label}</div>
    <div className="text-xl font-bold tabular-nums text-[#000066]">{value}</div>
    {hint ? <div className="text-[10px] text-slate-400 mt-0.5">{hint}</div> : null}
  </div>
);

const ChartCard: React.FC<{
  title: string;
  children: React.ReactNode;
  note?: string;
  tall?: boolean;
  hero?: boolean;
}> = ({ title, children, note, tall, hero }) => (
  <div className={`bg-white border border-slate-200 rounded-lg p-4 shadow-sm ${hero ? 'shadow-md' : ''}`}>
    <div className="flex items-center justify-between mb-3 gap-2">
      <h3 className={`${hero ? 'text-xl' : 'text-sm'} font-bold text-[#000066] flex items-center gap-2 min-w-0`}>
        {hero ? <TrendingUp size={18} className="text-[#000066] shrink-0" /> : null}
        <span className="truncate">{title}</span>
      </h3>
      {note ? <div className="text-[10px] text-slate-400 font-mono shrink-0">{note}</div> : null}
    </div>
    <div className={hero ? 'h-[380px]' : tall ? 'h-[320px]' : 'h-[260px]'}>{children}</div>
  </div>
);

const CarryView: React.FC = () => {
  const [universe, setUniverse] = useState<CarryInstrument[]>([]);
  const [selected, setSelected] = useState<string[]>(['IF']);
  const [carryMode, setCarryMode] = useState<CarryMode>('consecutive');
  const [asOf, setAsOf] = useState(todayISO());
  const [start, setStart] = useState(monthsAgoISO(12));
  const [end, setEnd] = useState(todayISO());
  const [anchor, setAnchor] = useState('F1');
  const [horizon, setHorizon] = useState('1M');
  const [tenorFocus, setTenorFocus] = useState('F2');
  const [spreadSign, setSpreadSign] = useState<'realised_minus_implied' | 'implied_minus_realised'>('realised_minus_implied');
  const [unit, setUnit] = useState<'ann' | 'basis'>('ann');
  const [histView, setHistView] = useState<'chart' | 'heatmap' | 'table'>('chart');
  const [heatMetric, setHeatMetric] = useState<'implied' | 'realised' | 'spread'>('implied');
  const [sortKey, setSortKey] = useState<keyof CarryPoint>('rank');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');

  const [curve, setCurve] = useState<CarryCurveResponse | null>(null);
  const [panel, setPanel] = useState<CarryPanelResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    fetchCarryUniverse(ac.signal)
      .then((u) => {
        if (ac.signal.aborted) return;
        setUniverse(u.instruments || []);
        const ready = (u.instruments || []).filter((i) => i.status === 'available').map((i) => i.id);
        if (ready.length && !ready.includes(selected[0])) setSelected([ready[0]]);
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError') return;
        setErr(String(e));
      });
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const primary = selected[0] || 'IF';
  const multi = selected.length > 1;

  useEffect(() => {
    if (!selected.length) return;
    const ac = new AbortController();
    setLoading(true);
    setErr(null);
    const curveP = fetchCarryCurve(
      {
        assets: selected.join(','),
        as_of_date: asOf,
        carry_mode: carryMode,
        anchor,
        axis_mode: 'rank',
        horizon,
        unit,
        spread_sign: spreadSign,
        momentum_lookback: 63,
        deseasonalize: false,
      },
      ac.signal,
    );
    const panelP = multi
      ? Promise.resolve(null)
      : fetchCarryPanel(
          {
            asset: primary,
            start_date: start,
            end_date: end,
            carry_mode: carryMode,
            anchor,
            horizon,
            unit,
            spread_sign: spreadSign,
            tenor_focus: tenorFocus,
            momentum_lookback: 63,
            deseasonalize: false,
          },
          ac.signal,
        );
    Promise.all([curveP, panelP])
      .then(([c, p]) => {
        if (ac.signal.aborted) return;
        setCurve(c);
        setPanel(p);
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setErr(String(e));
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, [selected, asOf, start, end, carryMode, anchor, horizon, tenorFocus, spreadSign, unit, multi, primary]);

  useEffect(() => {
    if (carryMode === 'consecutive' && tenorFocus === 'F1') setTenorFocus('F2');
  }, [carryMode, tenorFocus]);

  const singlePoints: CarryPoint[] = useMemo(() => {
    if (!curve) return [];
    if (curve.points) return curve.points;
    const first = curve.curves?.find((c) => c.asset === primary);
    return first?.points || [];
  }, [curve, primary]);

  const rankPoints = useMemo(
    () => [...singlePoints].sort((a, b) => a.rank - b.rank),
    [singlePoints],
  );

  const sortedPoints = useMemo(() => {
    const rows = [...singlePoints];
    rows.sort((a, b) => {
      const av = a[sortKey] as any;
      const bv = b[sortKey] as any;
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      if (av < bv) return sortDir === 'asc' ? -1 : 1;
      if (av > bv) return sortDir === 'asc' ? 1 : -1;
      return 0;
    });
    return rows;
  }, [singlePoints, sortKey, sortDir]);

  const rankChartData = useMemo(
    () =>
      rankPoints.map((p) => ({
        x: p.rank_label,
        implied: p.implied_carry != null ? p.implied_carry * 100 : undefined,
        realised: p.realised_carry != null ? p.realised_carry * 100 : undefined,
        spread: p.spread != null ? p.spread * 100 : undefined,
        mom: p.mom_3m != null ? p.mom_3m * 100 : undefined,
        contract: p.contract,
      })),
    [rankPoints],
  );

  const momBars = useMemo(
    () =>
      rankPoints.map((p) => ({
        x: p.rank_label,
        mom: p.mom_3m != null ? p.mom_3m * 100 : undefined,
        contract: p.contract,
      })),
    [rankPoints],
  );

  const multiOverlay = useMemo(() => {
    if (!multi || !curve?.curves) return { rows: [] as Record<string, number | string>[], assets: [] as string[] };
    const byX = new Map<string, Record<string, number | string>>();
    const assets = curve.curves.map((c, i) => c.asset || `A${i}`);
    curve.curves.forEach((c, i) => {
      const key = c.asset || `A${i}`;
      for (const p of c.points || []) {
        const x = p.rank_label;
        const row = byX.get(x) || { x };
        if (p.implied_carry != null) row[key] = p.implied_carry * 100;
        byX.set(x, row);
      }
    });
    const rows = Array.from(byX.values()).sort((a, b) => rankNum(String(a.x)) - rankNum(String(b.x)));
    return { rows, assets };
  }, [multi, curve]);

  const seriesData = useMemo(
    () =>
      (panel?.spread_series || []).map((r) => ({
        d: r.d,
        implied: r.implied != null ? r.implied * 100 : null,
        realised: r.realised != null ? r.realised * 100 : null,
        spread: r.spread != null ? r.spread * 100 : null,
        incomplete: r.incomplete_forward,
      })),
    [panel],
  );

  const histTableRows = useMemo(() => {
    const byKey = new Map<string, any>();
    for (const r of panel?.implied_panel || []) {
      byKey.set(`${r.d}|${r.tenor}`, {
        d: r.d,
        tenor: r.tenor,
        contract: r.contract,
        implied: r.v,
        realised: null as number | null,
        spread: null as number | null,
        incomplete_forward: !!r.incomplete_forward,
        flags: r.flags || [],
      });
    }
    for (const r of panel?.realised_panel || []) {
      const row = byKey.get(`${r.d}|${r.tenor}`) || {
        d: r.d, tenor: r.tenor, contract: r.contract, implied: null, realised: null, spread: null, incomplete_forward: false, flags: [],
      };
      row.realised = r.v;
      row.incomplete_forward = row.incomplete_forward || !!r.incomplete_forward;
      byKey.set(`${r.d}|${r.tenor}`, row);
    }
    for (const r of panel?.spread_panel || []) {
      const row = byKey.get(`${r.d}|${r.tenor}`) || {
        d: r.d, tenor: r.tenor, contract: r.contract, implied: null, realised: null, spread: null, incomplete_forward: false, flags: [],
      };
      row.spread = r.v;
      row.incomplete_forward = row.incomplete_forward || !!r.incomplete_forward;
      byKey.set(`${r.d}|${r.tenor}`, row);
    }
    return Array.from(byKey.values()).sort((a, b) => (a.d < b.d ? 1 : a.d > b.d ? -1 : 0)).slice(0, 800);
  }, [panel]);

  const heatMatrix = useMemo(() => {
    const src =
      heatMetric === 'implied'
        ? panel?.implied_panel
        : heatMetric === 'realised'
          ? panel?.realised_panel
          : panel?.spread_panel;
    const rows = src || [];
    const dates = Array.from(new Set(rows.map((r) => r.d))).slice(-60);
    const tenors = Array.from(new Set(rows.map((r) => r.tenor))).sort((a, b) => rankNum(a) - rankNum(b));
    const map = new Map<string, { v: number | null; incomplete?: boolean }>();
    for (const r of rows) {
      map.set(`${r.d}|${r.tenor}`, { v: r.v, incomplete: r.incomplete_forward });
    }
    const vals = rows.map((r) => r.v).filter((v): v is number => v != null && Number.isFinite(v));
    const absMax = vals.length ? Math.max(...vals.map((v) => Math.abs(v))) : 0.01;
    return { dates, tenors, map, absMax };
  }, [panel, heatMetric]);

  const heatColor = (v: number | null | undefined, absMax: number) => {
    if (v == null || !Number.isFinite(v) || absMax <= 0) return '#f8fafc';
    const t = Math.max(-1, Math.min(1, v / absMax));
    if (t >= 0) return `rgba(0, 0, 102, ${0.12 + 0.72 * t})`;
    return `rgba(226, 0, 0, ${0.12 + 0.72 * Math.abs(t)})`;
  };

  const instMeta = useMemo(() => {
    const m = new Map(universe.map((u) => [u.id, u]));
    return m;
  }, [universe]);

  const grouped = useMemo(() => {
    const g = new Map<string, CarryInstrument[]>();
    for (const i of universe) {
      const list = g.get(i.asset_class_label) || [];
      list.push(i);
      g.set(i.asset_class_label, list);
    }
    return Array.from(g.entries());
  }, [universe]);

  const focusRanks = useMemo(() => {
    const labels = rankPoints.map((p) => p.rank_label);
    const uniq = labels.length ? labels : RANK_FOCUS;
    return carryMode === 'consecutive' ? uniq.filter((r) => r !== 'F1') : uniq.filter((r) => r !== anchor);
  }, [rankPoints, carryMode, anchor]);

  useSyncAgentContext({
    viewName: 'Carry',
    moduleTag: 'general' as any,
    activeRunId: null,
    focusTarget: primary,
    activeParams: {
      assets: selected.join(','),
      carry_mode: carryMode,
      as_of: asOf,
      horizon,
      anchor,
      tenor_focus: tenorFocus,
    },
    kpiSummary: {
      avg_implied: (panel?.kpis?.avg_implied as number | null | undefined) ?? null,
      avg_realised: (panel?.kpis?.avg_realised as number | null | undefined) ?? null,
      hit_rate: (panel?.kpis?.hit_rate as number | null | undefined) ?? null,
    },
  });

  const toggleAsset = (id: string, available: boolean) => {
    if (!available) return;
    setSelected((prev) => {
      if (prev.includes(id)) {
        const next = prev.filter((x) => x !== id);
        return next.length ? next : prev;
      }
      return [...prev, id];
    });
  };

  const toggleSort = (key: keyof CarryPoint) => {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else {
      setSortKey(key);
      setSortDir('asc');
    }
  };

  const pickFocus = (rankLabel: string) => {
    if (!rankLabel) return;
    if (carryMode === 'consecutive' && rankLabel === 'F1') return;
    if (carryMode === 'vs_anchor' && rankLabel === anchor) return;
    setTenorFocus(rankLabel);
  };

  const kpis = panel?.kpis || {};
  const sourceHint =
    (curve && 'source_db' in curve && curve.source_db) ||
    panel?.source_db ||
    instMeta.get(primary)?.source_db ||
    '—';
  const latestHint =
    (curve && 'latest_date' in curve && curve.latest_date) ||
    panel?.latest_date ||
    instMeta.get(primary)?.latest_date ||
    '—';
  const asOfUsed =
    (curve && 'as_of_date' in curve && curve.as_of_date) || asOf;
  const modeCaption =
    carryMode === 'consecutive'
      ? 'Consecutive local carry · Fk = ln(F_{k-1}/F_k)/ΔT · F1 is the front leg'
      : `vs_anchor · Fk vs ${anchor} · ln(F_ref/F_k)/ΔT`;
  const unitCaption = unit === 'ann' ? 'annualized %' : 'raw basis %';
  const spreadCaption =
    spreadSign === 'realised_minus_implied' ? 'Realised − Implied' : 'Implied − Realised';

  return (
    <div className="p-4 space-y-4 min-h-[70vh]">
      <div className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-xl font-bold text-[#000066] flex items-center gap-2">
              <Layers size={18} />
              Carry Research
            </h2>
            <p className="text-[10px] text-slate-400 mt-1 font-mono">
              Listed futures · F-rank cross-section · source {sourceHint} · latest {latestHint}
              {loading ? ' · loading…' : ''}
            </p>
          </div>
          {err && <div className="text-[11px] text-[#E20000] max-w-md truncate">{err}</div>}
        </div>

        <div className="space-y-2">
          {!universe.length && (
            <div className="text-[10px] text-slate-400 font-mono">Loading listed universe…</div>
          )}
          {grouped.map(([label, items]) => (
            <div key={label} className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500 w-24 shrink-0">{label}</span>
              {items.map((it) => {
                const on = selected.includes(it.id);
                const avail = it.status === 'available';
                return (
                  <button
                    key={it.id}
                    type="button"
                    disabled={!avail}
                    title={
                      avail
                        ? `${it.source_db || ''} @ ${it.latest_date || ''}`
                        : it.reason || 'data unavailable / pending feed'
                    }
                    onClick={() => toggleAsset(it.id, avail)}
                    className={`text-[10px] font-bold px-2.5 py-1 rounded-full border transition ${
                      !avail
                        ? 'bg-slate-100 text-slate-400 border-slate-200 cursor-not-allowed'
                        : on
                          ? 'bg-[#000066] text-white border-[#000066]'
                          : 'bg-white text-[#000066] border-slate-200 hover:border-[#000066]'
                    }`}
                  >
                    {it.id}
                    {avail && it.latest_date ? (
                      <span className={`ml-1 font-mono ${on ? 'text-[#FFF100]' : 'text-slate-400'}`}>
                        {String(it.latest_date).slice(5)}
                      </span>
                    ) : (
                      <span className="ml-1 text-slate-400">pending</span>
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </div>

        <div className="flex flex-wrap gap-3 items-end">
          <div className="flex flex-col gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Carry mode</span>
            <Seg
              options={[
                { id: 'consecutive', label: 'Consecutive' },
                { id: 'vs_anchor', label: `vs ${anchor}` },
              ]}
              value={carryMode}
              onChange={(id) => setCarryMode(id as CarryMode)}
            />
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Unit</span>
            <Seg
              options={[
                { id: 'ann', label: 'Annualized' },
                { id: 'basis', label: 'Raw basis' },
              ]}
              value={unit}
              onChange={(id) => setUnit(id as 'ann' | 'basis')}
            />
          </div>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">As-of</span>
            <input type="date" className={selectClass} value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Start</span>
            <input type="date" className={selectClass} value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">End</span>
            <input type="date" className={selectClass} value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Anchor</span>
            <select className={selectClass} value={anchor} onChange={(e) => setAnchor(e.target.value)}>
              {['F1', 'F2', 'F3'].map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Horizon</span>
            <select className={selectClass} value={horizon} onChange={(e) => setHorizon(e.target.value)}>
              <option value="1M">1M</option>
              <option value="3M">3M</option>
              <option value="roll_to_expiry">Roll to expiry</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Rank focus</span>
            <select className={selectClass} value={tenorFocus} onChange={(e) => setTenorFocus(e.target.value)}>
              {(focusRanks.length ? focusRanks : RANK_FOCUS).map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Spread</span>
            <select className={selectClass} value={spreadSign} onChange={(e) => setSpreadSign(e.target.value as any)}>
              <option value="realised_minus_implied">Realised − Implied</option>
              <option value="implied_minus_realised">Implied − Realised</option>
            </select>
          </label>
        </div>
        <div className="text-[10px] text-slate-500 bg-slate-50 border border-slate-100 rounded px-2 py-1.5">
          {modeCaption} · {unitCaption} · as-of used <span className="font-mono text-[#000066]">{asOfUsed}</span>
          {multi ? ' · multi-asset overlay on the same F ranks' : ` · click a rank to set historical focus ${tenorFocus}`}
        </div>
      </div>

      {multi ? (
        <ChartCard
          hero
          title="Implied carry by F rank"
          note={`${carryMode} · ${asOfUsed}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={multiOverlay.rows}>
              <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
              <XAxis dataKey="x" tick={{ fontSize: 11, fill: '#475569' }} />
              <YAxis tick={{ fontSize: 10, fill: '#475569' }} unit="%" />
              <Tooltip contentStyle={{ fontSize: 11 }} />
              <Legend />
              <ReferenceLine y={0} stroke="#94a3b8" />
              {multiOverlay.assets.map((a, i) => (
                <Line
                  key={a}
                  type="monotone"
                  dataKey={a}
                  stroke={SERIES[i % SERIES.length]}
                  strokeWidth={2}
                  connectNulls={false}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>
      ) : (
        <>
          <ChartCard
            hero
            title={
              carryMode === 'consecutive'
                ? 'Consecutive implied carry · F1 F2 F3 …'
                : `Implied carry vs ${anchor} · F1 F2 F3 …`
            }
            note={`${primary} · ${asOfUsed}`}
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={rankChartData}>
                <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                <XAxis dataKey="x" tick={{ fontSize: 11, fill: '#475569' }} />
                <YAxis tick={{ fontSize: 10, fill: '#475569' }} unit="%" />
                <Tooltip contentStyle={{ fontSize: 11 }} />
                <Legend />
                <ReferenceLine y={0} stroke="#94a3b8" />
                <Line type="monotone" dataKey="implied" name="Implied carry" stroke="#000066" strokeWidth={2} connectNulls={false} />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <ChartCard
              tall
              title="Implied vs Realised · same F ranks"
              note={`${horizon} · ${spreadCaption}`}
            >
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={rankChartData}>
                  <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                  <XAxis dataKey="x" tick={{ fontSize: 10, fill: '#475569' }} />
                  <YAxis tick={{ fontSize: 10, fill: '#475569' }} unit="%" />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Legend />
                  <ReferenceLine y={0} stroke="#94a3b8" />
                  <Line type="monotone" dataKey="implied" name="Implied" stroke="#000066" strokeWidth={2} connectNulls={false} />
                  <Line type="monotone" dataKey="realised" name="Realised" stroke="#E20000" strokeWidth={2} connectNulls={false} />
                  <Bar dataKey="spread" name="Spread" fill="#EAB308" opacity={0.45} />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard tall title="3M carry momentum · same F ranks" note="IC(t) − IC(t−63)">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={momBars}>
                  <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                  <XAxis dataKey="x" tick={{ fontSize: 10, fill: '#475569' }} />
                  <YAxis tick={{ fontSize: 10, fill: '#475569' }} unit="%" />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <ReferenceLine y={0} stroke="#94a3b8" />
                  <Bar dataKey="mom" name="Δ implied (3M)">
                    {momBars.map((r, i) => (
                      <Cell
                        key={i}
                        fill={r.mom == null ? '#e2e8f0' : r.mom >= 0 ? '#000066' : '#E20000'}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>
          {curve && 'best_mom_contract' in curve && (
            <p className="text-[10px] text-slate-500 -mt-2">
              Best mom: <span className="font-mono text-[#000066]">{curve.best_mom_contract || '—'}</span>
              {' · '}
              Worst: <span className="font-mono text-[#E20000]">{(curve as any).worst_mom_contract || '—'}</span>
            </p>
          )}
        </>
      )}

      <div className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
        <h3 className="text-sm font-bold text-[#000066] mb-2">Cross-sectional snapshot · F ranks</h3>
        <div className="overflow-auto max-h-72">
          <table className="min-w-full text-[10px]">
            <thead className="sticky top-0 bg-slate-50 text-slate-500 uppercase tracking-wide">
              <tr>
                {(['rank', 'contract', 'expiry', 'F', 'F_ref', 'delta_t', 'implied_carry', 'realised_carry', 'spread', 'mom_3m'] as const).map((k) => (
                  <th
                    key={k}
                    className="px-2 py-1 text-left cursor-pointer select-none font-bold"
                    onClick={() => toggleSort(k as keyof CarryPoint)}
                  >
                    {k === 'rank' ? 'F' : k}{sortKey === k ? (sortDir === 'asc' ? ' ↑' : ' ↓') : ''}
                  </th>
                ))}
                <th className="px-2 py-1 text-left font-bold">pair</th>
                <th className="px-2 py-1 text-left font-bold">flags</th>
              </tr>
            </thead>
            <tbody>
              {sortedPoints.map((p) => (
                <tr
                  key={p.contract}
                  className={`border-t border-slate-100 hover:bg-slate-50 cursor-pointer ${
                    p.rank_label === tenorFocus ? 'bg-[#000066]/5' : ''
                  }`}
                  onClick={() => pickFocus(p.rank_label)}
                >
                  <td className="px-2 py-1 font-bold text-[#000066]">{p.rank_label}</td>
                  <td className="px-2 py-1 font-mono">{p.contract}</td>
                  <td className="px-2 py-1">{p.expiry}</td>
                  <td className="px-2 py-1">{p.F?.toFixed?.(2) ?? '—'}</td>
                  <td className="px-2 py-1">{p.F_ref != null ? Number(p.F_ref).toFixed(2) : '—'}</td>
                  <td className="px-2 py-1">{p.delta_t != null ? Number(p.delta_t).toFixed(3) : '—'}</td>
                  <td className="px-2 py-1">{pct(p.implied_carry)}</td>
                  <td className="px-2 py-1">{pct(p.realised_carry)}</td>
                  <td className="px-2 py-1">{pct(p.spread)}</td>
                  <td className="px-2 py-1">{pct(p.mom_3m)}</td>
                  <td className="px-2 py-1 font-mono text-slate-500">{pairLabel(p, carryMode)}</td>
                  <td className="px-2 py-1">
                    {(p.flags || []).map((f) => (
                      <span
                        key={f}
                        className={`inline-block mr-1 px-1 rounded ${
                          f === 'incomplete_forward'
                            ? 'bg-[#FFF100] text-[#000066]'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {f}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
              {!sortedPoints.length && (
                <tr><td colSpan={12} className="px-2 py-4 text-slate-400 text-center">No curve points</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {!multi && (
        <>
          <div className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-[#000066]">
                Rank focus {tenorFocus} · Implied vs Realised over time
              </h3>
              <div className="flex flex-wrap gap-2 items-center">
                <Seg
                  options={[
                    { id: 'chart', label: 'Chart' },
                    { id: 'heatmap', label: 'Heatmap' },
                    { id: 'table', label: 'Panel table' },
                  ]}
                  value={histView}
                  onChange={(id) => setHistView(id as 'chart' | 'heatmap' | 'table')}
                />
                {histView === 'heatmap' && (
                  <Seg
                    options={[
                      { id: 'implied', label: 'Implied' },
                      { id: 'realised', label: 'Realised' },
                      { id: 'spread', label: 'Spread' },
                    ]}
                    value={heatMetric}
                    onChange={(id) => setHeatMetric(id as 'implied' | 'realised' | 'spread')}
                  />
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2">
              <Kpi label="Latest front" value={pct(kpis.latest_front_carry as number)} />
              <Kpi label="Best tenor" value={String(kpis.best_carry_tenor ?? '—')} />
              <Kpi label="Avg implied" value={pct(kpis.avg_implied as number)} />
              <Kpi label="Avg realised" value={pct(kpis.avg_realised as number)} />
              <Kpi label="Avg spread" value={pct(kpis.avg_spread as number)} />
              <Kpi
                label="Hit rate"
                value={kpis.hit_rate != null ? `${(Number(kpis.hit_rate) * 100).toFixed(1)}%` : '—'}
              />
            </div>

            {histView === 'chart' ? (
              <ChartZoomFrame data={seriesData as any} yKeys={['implied', 'realised', 'spread']} height={280} dateKey="d">
                {(win) => (
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={win.data}>
                      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                      <XAxis dataKey="d" tick={{ fontSize: 9, fill: '#475569' }} minTickGap={40} />
                      <YAxis domain={win.yDomain ?? ['auto', 'auto']} allowDataOverflow tick={{ fontSize: 10, fill: '#475569' }} unit="%" />
                      <Tooltip contentStyle={{ fontSize: 11 }} />
                      <Legend />
                      <ReferenceLine y={0} stroke={MUTED} />
                      <Area type="monotone" dataKey="spread" name="Spread" fill="#EAB308" stroke="#EAB308" fillOpacity={0.25} connectNulls />
                      <Line type="monotone" dataKey="implied" name="Implied" stroke="#000066" dot={false} strokeWidth={2} connectNulls />
                      <Line type="monotone" dataKey="realised" name="Realised" stroke="#E20000" dot={false} strokeWidth={2} connectNulls />
                    </ComposedChart>
                  </ResponsiveContainer>
                )}
              </ChartZoomFrame>
            ) : histView === 'heatmap' ? (
              <div className="overflow-auto max-h-96 border border-slate-100 rounded">
                <table className="text-[9px] border-collapse">
                  <thead className="sticky top-0 bg-white z-10">
                    <tr>
                      <th className="px-1 py-1 text-left text-slate-500">Date \\ F</th>
                      {heatMatrix.tenors.map((tn) => (
                        <th
                          key={tn}
                          className={`px-1 py-1 text-center font-mono cursor-pointer ${
                            tn === tenorFocus ? 'text-[#000066] font-bold' : 'text-slate-500'
                          }`}
                          onClick={() => pickFocus(tn)}
                        >
                          {tn}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[...heatMatrix.dates].reverse().map((d) => (
                      <tr key={d}>
                        <td className="px-1 py-0.5 font-mono text-slate-500 sticky left-0 bg-white">{d.slice(5)}</td>
                        {heatMatrix.tenors.map((tn) => {
                          const cell = heatMatrix.map.get(`${d}|${tn}`);
                          const v = cell?.v;
                          const pos = v != null && v >= 0;
                          return (
                            <td
                              key={tn}
                              title={`${d} ${tn}: ${pct(v)}${cell?.incomplete ? ' [incomplete_forward]' : ''}`}
                              className="px-1 py-0.5 text-center font-mono relative"
                              style={{
                                background: heatColor(v, heatMatrix.absMax),
                                color: v == null ? '#94a3b8' : pos && Math.abs(v) / heatMatrix.absMax > 0.55 ? '#fff' : '#0f172a',
                                minWidth: 36,
                                outline: tn === tenorFocus ? '1px solid #EAB308' : undefined,
                              }}
                            >
                              {v == null ? '·' : (v * 100).toFixed(1)}
                              {cell?.incomplete ? (
                                <span className="absolute top-0 right-0 w-1.5 h-1.5 bg-[#FFF100] rounded-full" />
                              ) : null}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                    {!heatMatrix.dates.length && (
                      <tr><td className="px-2 py-4 text-slate-400" colSpan={99}>No heatmap rows</td></tr>
                    )}
                  </tbody>
                </table>
                <p className="text-[9px] text-slate-400 mt-1 px-1">
                  Gold dot = incomplete_forward · navy positive / red negative {heatMetric} (annualized %)
                </p>
              </div>
            ) : (
              <div className="overflow-auto max-h-80">
                <table className="min-w-full text-[10px]">
                  <thead className="sticky top-0 bg-slate-50 text-slate-500 uppercase">
                    <tr>
                      <th className="px-2 py-1 text-left">Date</th>
                      <th className="px-2 py-1 text-left">F</th>
                      <th className="px-2 py-1 text-left">Contract</th>
                      <th className="px-2 py-1 text-left">Implied</th>
                      <th className="px-2 py-1 text-left">Realised</th>
                      <th className="px-2 py-1 text-left">Spread</th>
                      <th className="px-2 py-1 text-left">Flags</th>
                    </tr>
                  </thead>
                  <tbody>
                    {histTableRows.map((r: any, i: number) => (
                      <tr
                        key={`${r.d}-${r.tenor}-${i}`}
                        className={`border-t border-slate-100 ${r.tenor === tenorFocus ? 'bg-[#000066]/5' : ''}`}
                      >
                        <td className="px-2 py-1 font-mono">{r.d}</td>
                        <td className="px-2 py-1 font-bold text-[#000066]">{r.tenor}</td>
                        <td className="px-2 py-1 font-mono">{r.contract}</td>
                        <td className="px-2 py-1">{pct(r.implied)}</td>
                        <td className="px-2 py-1">{pct(r.realised)}</td>
                        <td className="px-2 py-1">{pct(r.spread)}</td>
                        <td className="px-2 py-1">
                          {r.incomplete_forward && (
                            <span className="bg-[#FFF100] text-[#000066] px-1 rounded">incomplete_forward</span>
                          )}
                        </td>
                      </tr>
                    ))}
                    {!histTableRows.length && (
                      <tr><td colSpan={7} className="px-2 py-4 text-center text-slate-400">No panel rows</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
};

export default CarryView;
