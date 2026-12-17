/**
 * Carry research tab — listed futures implied / realised roll yield.
 * Intentionally does NOT import fetchSynthTenors or any continuous/c1 helpers.
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip,
  Legend, ResponsiveContainer, ReferenceLine, Cell, Area, ComposedChart,
} from 'recharts';
import {
  fetchCarryUniverse, fetchCarryCurve, fetchCarryPanel,
  CarryMode, CarryInstrument, CarryPoint, CarryPanelResponse, CarryCurveResponse,
} from '../../services/api_v1/carry';
import ChartZoomFrame from './ChartZoomFrame';
import { useSyncAgentContext } from '../../hooks/useSyncAgentContext';

const selectClass =
  'border border-slate-200 rounded px-2 py-1 text-xs bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-[#000066]';

const COLORS = ['#000066', '#EAB308', '#E20000', '#16a34a', '#7c3aed', '#0891b2'];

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

const CarryView: React.FC = () => {
  const [universe, setUniverse] = useState<CarryInstrument[]>([]);
  const [selected, setSelected] = useState<string[]>(['IF']);
  const [carryMode, setCarryMode] = useState<CarryMode>('vs_anchor');
  const [asOf, setAsOf] = useState(todayISO());
  const [start, setStart] = useState(monthsAgoISO(12));
  const [end, setEnd] = useState(todayISO());
  const [anchor, setAnchor] = useState('F1');
  const [axisMode, setAxisMode] = useState<'expiry' | 'rank' | 'tenor'>('expiry');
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
        axis_mode: multi ? 'tenor' : axisMode,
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
  }, [selected, asOf, start, end, carryMode, anchor, axisMode, horizon, tenorFocus, spreadSign, unit, multi, primary]);

  const singlePoints: CarryPoint[] = useMemo(() => {
    if (!curve) return [];
    if (curve.points) return curve.points;
    const first = curve.curves?.find((c) => c.asset === primary);
    return first?.points || [];
  }, [curve, primary]);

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

  const curveChartData = useMemo(() => {
    return singlePoints
      .filter((p) => p.implied_carry != null || p.realised_carry != null)
      .map((p) => ({
        x: String(p.x ?? p.rank_label),
        implied: p.implied_carry != null ? p.implied_carry * 100 : null,
        realised: p.realised_carry != null ? p.realised_carry * 100 : null,
        spread: p.spread != null ? p.spread * 100 : null,
        mom: p.mom_3m != null ? p.mom_3m * 100 : null,
        contract: p.contract,
      }));
  }, [singlePoints]);

  const momBars = useMemo(
    () =>
      singlePoints
        .filter((p) => p.mom_3m != null)
        .map((p) => ({
          x: p.rank_label,
          mom: (p.mom_3m as number) * 100,
          contract: p.contract,
        })),
    [singlePoints],
  );

  const multiOverlay = useMemo(() => {
    if (!multi || !curve?.curves) return [];
    const byX = new Map<string, Record<string, number | string>>();
    curve.curves.forEach((c, i) => {
      const key = c.asset || `A${i}`;
      for (const p of c.points || []) {
        if (p.implied_carry == null) continue;
        const x = String(p.x ?? p.rank_label);
        const row = byX.get(x) || { x };
        row[key] = p.implied_carry * 100;
        byX.set(x, row);
      }
    });
    return Array.from(byX.values());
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
    const tenors = Array.from(new Set(rows.map((r) => r.tenor))).sort((a, b) => {
      const na = Number(String(a).replace(/\D/g, '')) || 0;
      const nb = Number(String(b).replace(/\D/g, '')) || 0;
      return na - nb;
    });
    const map = new Map<string, { v: number | null; incomplete?: boolean }>();
    for (const r of rows) {
      map.set(`${r.d}|${r.tenor}`, { v: r.v, incomplete: r.incomplete_forward });
    }
    const vals = rows.map((r) => r.v).filter((v): v is number => v != null && Number.isFinite(v));
    const absMax = vals.length ? Math.max(...vals.map((v) => Math.abs(v))) : 0.01;
    return { dates, tenors, map, absMax };
  }, [panel, heatMetric]);

  const heatColor = (v: number | null | undefined, absMax: number) => {
    if (v == null || !Number.isFinite(v) || absMax <= 0) return '#f1f5f9';
    const t = Math.max(-1, Math.min(1, v / absMax));
    if (t >= 0) {
      const a = Math.round(40 + 180 * t);
      return `rgba(22, 163, 74, ${0.15 + 0.7 * t})`;
    }
    const a = Math.abs(t);
    return `rgba(226, 0, 0, ${0.15 + 0.7 * a})`;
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

  return (
    <div className="p-4 space-y-4 bg-slate-50 min-h-[70vh]">
      <div className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-[#000066]">Carry Research</h2>
            <p className="text-[10px] text-slate-400">
              Listed futures only · source <span className="font-mono">{sourceHint}</span> · latest{' '}
              <span className="font-mono">{latestHint}</span>
              {loading ? ' · loading…' : ''}
            </p>
          </div>
          {err && <div className="text-[11px] text-[#E20000] max-w-md truncate">{err}</div>}
        </div>

        <div className="space-y-2">
          {grouped.map(([label, items]) => (
            <div key={label} className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-bold text-slate-500 w-24 shrink-0">{label}</span>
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
                    className={`text-[10px] px-2 py-0.5 rounded border ${
                      !avail
                        ? 'bg-slate-100 text-slate-400 border-slate-200 cursor-not-allowed'
                        : on
                          ? 'bg-[#000066] text-white border-[#000066]'
                          : 'bg-white text-slate-700 border-slate-200 hover:border-[#000066]'
                    }`}
                  >
                    {it.id}
                    {avail && it.latest_date ? (
                      <span className={`ml-1 ${on ? 'text-yellow-200' : 'text-slate-400'}`}>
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

        <div className="flex flex-wrap gap-3 items-end text-[11px]">
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Carry mode</span>
            <select className={selectClass} value={carryMode} onChange={(e) => setCarryMode(e.target.value as CarryMode)}>
              <option value="vs_anchor">vs_anchor (vs F1)</option>
              <option value="consecutive">consecutive (local)</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">As-of</span>
            <input type="date" className={selectClass} value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Start</span>
            <input type="date" className={selectClass} value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">End</span>
            <input type="date" className={selectClass} value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Anchor</span>
            <select className={selectClass} value={anchor} onChange={(e) => setAnchor(e.target.value)}>
              {['F1', 'F2', 'F3'].map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Axis</span>
            <select className={selectClass} value={axisMode} onChange={(e) => setAxisMode(e.target.value as any)} disabled={multi}>
              <option value="expiry">Expiry</option>
              <option value="rank">Rank</option>
              <option value="tenor">Tenor (M)</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Horizon</span>
            <select className={selectClass} value={horizon} onChange={(e) => setHorizon(e.target.value)}>
              <option value="1M">1M</option>
              <option value="3M">3M</option>
              <option value="roll_to_expiry">Roll to expiry</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Tenor focus</span>
            <select className={selectClass} value={tenorFocus} onChange={(e) => setTenorFocus(e.target.value)}>
              {['F2', 'F3', 'F4', 'F5'].map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Unit</span>
            <select className={selectClass} value={unit} onChange={(e) => setUnit(e.target.value as any)}>
              <option value="ann">Annualized</option>
              <option value="basis">Raw basis</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-slate-500 font-bold">Spread</span>
            <select className={selectClass} value={spreadSign} onChange={(e) => setSpreadSign(e.target.value as any)}>
              <option value="realised_minus_implied">Realised − Implied</option>
              <option value="implied_minus_realised">Implied − Realised</option>
            </select>
          </label>
        </div>
      </div>

      {/* Cross-section charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white border border-slate-200 rounded-lg p-3">
          <h3 className="text-xs font-bold text-[#000066] mb-2">
            {multi ? 'Multi-asset implied carry (tenor)' : `Implied vs Realised · ${carryMode}`}
          </h3>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              {multi ? (
                <LineChart data={multiOverlay}>
                  <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                  <XAxis dataKey="x" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 10 }} unit="%" />
                  <Tooltip />
                  <Legend />
                  {selected.map((a, i) => (
                    <Line key={a} type="monotone" dataKey={a} stroke={COLORS[i % COLORS.length]} dot={false} strokeWidth={2} connectNulls />
                  ))}
                </LineChart>
              ) : (
                <ComposedChart data={curveChartData}>
                  <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                  <XAxis dataKey="x" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 10 }} unit="%" />
                  <Tooltip />
                  <Legend />
                  <ReferenceLine y={0} stroke="#94a3b8" />
                  <Line type="monotone" dataKey="implied" name="Implied" stroke="#000066" strokeWidth={2} connectNulls />
                  <Line type="monotone" dataKey="realised" name="Realised" stroke="#E20000" strokeWidth={2} connectNulls />
                  <Bar dataKey="spread" name="Spread" fill="#EAB308" opacity={0.45} />
                </ComposedChart>
              )}
            </ResponsiveContainer>
          </div>
        </div>
        <div className="bg-white border border-slate-200 rounded-lg p-3">
          <h3 className="text-xs font-bold text-[#000066] mb-2">3M Carry Momentum</h3>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={momBars}>
                <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                <XAxis dataKey="x" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} unit="%" />
                <Tooltip />
                <ReferenceLine y={0} stroke="#94a3b8" />
                <Bar dataKey="mom" name="Δ implied (3M)">
                  {momBars.map((r, i) => (
                    <Cell key={i} fill={r.mom >= 0 ? '#16a34a' : '#E20000'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          {curve && 'best_mom_contract' in curve && (
            <p className="text-[10px] text-slate-500 mt-1">
              Best mom: <span className="font-mono">{curve.best_mom_contract || '—'}</span>
              {' · '}
              Worst: <span className="font-mono">{(curve as any).worst_mom_contract || '—'}</span>
            </p>
          )}
        </div>
      </div>

      {/* Snapshot table */}
      <div className="bg-white border border-slate-200 rounded-lg p-3">
        <h3 className="text-xs font-bold text-[#000066] mb-2">Cross-sectional snapshot table</h3>
        <div className="overflow-auto max-h-72">
          <table className="min-w-full text-[10px]">
            <thead className="sticky top-0 bg-slate-50 text-slate-600">
              <tr>
                {(['contract', 'expiry', 'rank', 'F', 'F_ref', 'delta_t', 'implied_carry', 'realised_carry', 'spread', 'mom_3m'] as const).map((k) => (
                  <th
                    key={k}
                    className="px-2 py-1 text-left cursor-pointer select-none"
                    onClick={() => toggleSort(k as keyof CarryPoint)}
                  >
                    {k}{sortKey === k ? (sortDir === 'asc' ? ' ↑' : ' ↓') : ''}
                  </th>
                ))}
                <th className="px-2 py-1 text-left">flags</th>
              </tr>
            </thead>
            <tbody>
              {sortedPoints.map((p) => (
                <tr key={p.contract} className="border-t border-slate-100 hover:bg-slate-50">
                  <td className="px-2 py-1 font-mono">{p.contract}</td>
                  <td className="px-2 py-1">{p.expiry}</td>
                  <td className="px-2 py-1">{p.rank_label}</td>
                  <td className="px-2 py-1">{p.F?.toFixed?.(2) ?? '—'}</td>
                  <td className="px-2 py-1">{p.F_ref != null ? Number(p.F_ref).toFixed(2) : '—'}</td>
                  <td className="px-2 py-1">{p.delta_t != null ? Number(p.delta_t).toFixed(3) : '—'}</td>
                  <td className="px-2 py-1">{pct(p.implied_carry)}</td>
                  <td className="px-2 py-1">{pct(p.realised_carry)}</td>
                  <td className="px-2 py-1">{pct(p.spread)}</td>
                  <td className="px-2 py-1">{pct(p.mom_3m)}</td>
                  <td className="px-2 py-1">
                    {(p.flags || []).map((f) => (
                      <span
                        key={f}
                        className={`inline-block mr-1 px-1 rounded ${
                          f === 'incomplete_forward' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {f}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
              {!sortedPoints.length && (
                <tr><td colSpan={11} className="px-2 py-4 text-slate-400 text-center">No curve points</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Historical + KPIs (single asset) */}
      {!multi && (
        <>
          <div className="bg-white border border-slate-200 rounded-lg p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-bold text-[#000066]">
                Implied vs Realised over time · focus {tenorFocus}
              </h3>
              <div className="flex flex-wrap gap-1 items-center">
                {(['chart', 'heatmap', 'table'] as const).map((v) => (
                  <button
                    key={v}
                    type="button"
                    className={`text-[10px] px-2 py-0.5 border rounded ${histView === v ? 'bg-[#000066] text-white' : 'bg-white'}`}
                    onClick={() => setHistView(v)}
                  >
                    {v === 'chart' ? 'Chart' : v === 'heatmap' ? 'Heatmap' : 'Panel table'}
                  </button>
                ))}
                {histView === 'heatmap' && (
                  <select className={selectClass} value={heatMetric} onChange={(e) => setHeatMetric(e.target.value as any)}>
                    <option value="implied">Implied</option>
                    <option value="realised">Realised</option>
                    <option value="spread">Spread</option>
                  </select>
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-6 gap-2 text-[10px]">
              {[
                ['Latest front', pct(kpis.latest_front_carry as number)],
                ['Best tenor', String(kpis.best_carry_tenor ?? '—')],
                ['Avg implied', pct(kpis.avg_implied as number)],
                ['Avg realised', pct(kpis.avg_realised as number)],
                ['Avg spread', pct(kpis.avg_spread as number)],
                ['Hit rate', kpis.hit_rate != null ? `${(Number(kpis.hit_rate) * 100).toFixed(1)}%` : '—'],
              ].map(([lab, val]) => (
                <div key={String(lab)} className="border border-slate-100 rounded px-2 py-1">
                  <div className="text-slate-400 font-bold">{lab}</div>
                  <div className="text-[#000066] font-mono text-xs">{val}</div>
                </div>
              ))}
            </div>

            {histView === 'chart' ? (
              <ChartZoomFrame data={seriesData as any} yKeys={['implied', 'realised', 'spread']} height={280} dateKey="d">
                {(win) => (
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={win.data}>
                      <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
                      <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                      <YAxis domain={win.yDomain ?? ['auto', 'auto']} allowDataOverflow tick={{ fontSize: 10 }} unit="%" />
                      <Tooltip />
                      <Legend />
                      <ReferenceLine y={0} stroke="#94a3b8" />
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
                      <th className="px-1 py-1 text-left text-slate-500">Date \\ Tenor</th>
                      {heatMatrix.tenors.map((tn) => (
                        <th key={tn} className="px-1 py-1 text-center text-slate-500 font-mono">{tn}</th>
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
                          return (
                            <td
                              key={tn}
                              title={`${d} ${tn}: ${pct(v)}${cell?.incomplete ? ' [incomplete_forward]' : ''}`}
                              className="px-1 py-0.5 text-center font-mono relative"
                              style={{ background: heatColor(v, heatMatrix.absMax), minWidth: 36 }}
                            >
                              {v == null ? '·' : (v * 100).toFixed(1)}
                              {cell?.incomplete ? (
                                <span className="absolute top-0 right-0 w-1.5 h-1.5 bg-amber-500 rounded-full" />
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
                  Amber dot = incomplete_forward · green/red = +/- {heatMetric} (annualized %)
                </p>
              </div>
            ) : (
              <div className="overflow-auto max-h-80">
                <table className="min-w-full text-[10px]">
                  <thead className="sticky top-0 bg-slate-50">
                    <tr>
                      <th className="px-2 py-1 text-left">Date</th>
                      <th className="px-2 py-1 text-left">Tenor</th>
                      <th className="px-2 py-1 text-left">Contract</th>
                      <th className="px-2 py-1 text-left">Implied</th>
                      <th className="px-2 py-1 text-left">Realised</th>
                      <th className="px-2 py-1 text-left">Spread</th>
                      <th className="px-2 py-1 text-left">Flags</th>
                    </tr>
                  </thead>
                  <tbody>
                    {histTableRows.map((r: any, i: number) => (
                      <tr key={`${r.d}-${r.tenor}-${i}`} className="border-t border-slate-100">
                        <td className="px-2 py-1 font-mono">{r.d}</td>
                        <td className="px-2 py-1">{r.tenor}</td>
                        <td className="px-2 py-1 font-mono">{r.contract}</td>
                        <td className="px-2 py-1">{pct(r.implied)}</td>
                        <td className="px-2 py-1">{pct(r.realised)}</td>
                        <td className="px-2 py-1">{pct(r.spread)}</td>
                        <td className="px-2 py-1">
                          {r.incomplete_forward && (
                            <span className="bg-amber-100 text-amber-800 px-1 rounded">incomplete_forward</span>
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
