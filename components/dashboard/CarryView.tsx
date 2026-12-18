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
import { Info, Layers } from 'lucide-react';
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
const AXIS = '#475569';
const SERIES = [NAVY, GOLD, RED, '#1d4ed8', '#713F12', '#7F1D1D'];

const selectClass =
  'border border-slate-200 rounded px-2 py-1 text-xs bg-white text-[#000066] font-bold focus:outline-none focus:ring-2 focus:ring-[#000066]';

const RANK_FOCUS = ['F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8'];

const CHART_MARGIN = { top: 6, right: 16, left: 8, bottom: 32 };
const AXIS_TICK = { fontSize: 10, fill: AXIS };
const AXIS_LABEL = { fontSize: 11, fill: AXIS, fontWeight: 600 as const };
const LEGEND_STYLE = { fontSize: 10 };

const FORMULA_DICT: { k: string; v: string }[] = [
  { k: 'Rank', v: 'F1, F2, … = listed contracts on that day, nearest expiry first. Fk is a rank; the YYMM behind it rolls.' },
  { k: 'Price', v: 'F = close of the listed contract. Day count ACT/365.25. No continuous or c1 series.' },
  { k: 'ΔT', v: 'ΔT = (expiry_target − expiry_ref) / 365.25 years. Skip the pair if ΔT ≤ 1/365.25.' },
  { k: 'IC consecutive', v: 'IC_k = ln(F_{k−1} / F_k) / ΔT_k. F1 has no prior leg, so IC_1 is blank.' },
  { k: 'IC vs anchor', v: 'IC_k = ln(F_ref / F_k) / ΔT_k. The live anchor is the chosen F rank, or the next rank if that contract has fewer than 5 calendar days left.' },
  { k: 'IC basis', v: 'Raw basis: IC = (F_ref − F) / F_ref. No division by ΔT or holding period.' },
  { k: 'RC', v: 'RC = [ln(F_ref,exit / F_ref,entry) − ln(F_k,exit / F_k,entry)] / h, h = (exit − entry) / 365.25. Same two contract codes from entry to exit.' },
  { k: 'Horizon', v: '1M = 30 calendar days; 3M = 91 calendar days; Roll = last session before the earlier of the two expiries. Exit = last session on or before that date with both closes, and before either expiry.' },
  { k: 'Spread', v: 'Default Spread = RC − IC. The sign control can flip it to IC − RC.' },
  { k: 'Mom 3M', v: 'Mom_k(t) = IC_k(t) − IC_k(t−63 sessions). Same rank slot; the contract behind that rank may have rolled.' },
  { k: 'incomplete_forward', v: 'Exit did not reach the last session inside the horizon, or the tape ends before the horizon date. The point can still plot. KPI averages drop these days.' },
  { k: 'Hit rate', v: 'Share of complete focus-rank days where RC ≥ IC.' },
  { k: 'Latest front', v: 'First non-blank IC on the latest cross-section. Under consecutive this is usually F2.' },
];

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

function contractYm(p?: { contract_ym?: string; contract?: string } | null): string {
  if (!p) return '';
  if (p.contract_ym) return String(p.contract_ym);
  const m = String(p.contract || '').match(/(\d{4})/);
  return m ? m[1] : '';
}

function pairLabel(p: CarryPoint, mode: CarryMode): string {
  if (mode === 'consecutive') {
    if (p.rank <= 1 || (p.flags || []).includes('anchor')) return `${p.rank_label} · ${p.contract} · front`;
    return `${p.ref_contract || `F${p.rank - 1}`} → ${p.contract}`;
  }
  if ((p.flags || []).includes('anchor')) return `${p.rank_label} · ${p.contract} · anchor`;
  return p.ref_contract ? `${p.ref_contract} → ${p.contract}` : p.rank_label;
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

const Section: React.FC<{ title: string; sub?: string; children: React.ReactNode }> = ({ title, sub, children }) => (
  <section className="space-y-2">
    <div className="flex flex-wrap items-baseline gap-2 px-0.5">
      <h3 className="text-xs font-bold text-[#000066]">{title}</h3>
      {sub ? <span className="text-[10px] text-slate-400">{sub}</span> : null}
    </div>
    {children}
  </section>
);

const ChartCard: React.FC<{
  title: string;
  children: React.ReactNode;
  note?: string;
  caption?: string;
  tall?: boolean;
  hero?: boolean;
}> = ({ title, children, note, caption, tall, hero }) => (
  <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
    <div className="flex items-center justify-between mb-1 gap-2">
      <div className="text-xs font-bold text-[#000066] min-w-0 truncate">{title}</div>
      {note ? <div className="text-[10px] text-slate-400 font-mono shrink-0">{note}</div> : null}
    </div>
    {caption ? <p className="text-[10px] text-slate-500 mb-2 leading-snug">{caption}</p> : null}
    <div className={hero ? 'h-[360px]' : tall ? 'h-[340px]' : 'h-[280px]'}>{children}</div>
  </div>
);

const RankStrip: React.FC<{
  points: CarryPoint[];
  focus: string;
  onPick: (rank: string) => void;
}> = ({ points, focus, onPick }) => {
  if (!points.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {points.map((p) => {
        const on = p.rank_label === focus;
        return (
          <button
            key={p.contract}
            type="button"
            onClick={() => onPick(p.rank_label)}
            title={`${p.rank_label} = ${p.contract} · expiry ${p.expiry}`}
            className={`text-[10px] font-mono px-2 py-1 rounded border transition ${
              on
                ? 'bg-[#000066] text-white border-[#000066]'
                : 'bg-white text-[#000066] border-slate-200 hover:border-[#000066]'
            }`}
          >
            <span className="font-bold">{p.rank_label}</span>
            <span className={`ml-1 ${on ? 'text-[#FFF100]' : 'text-slate-500'}`}>{p.contract}</span>
          </button>
        );
      })}
    </div>
  );
};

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
  const [showDict, setShowDict] = useState(false);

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

  const rankLookup = useMemo(() => {
    const m = new Map<string, CarryPoint>();
    for (const p of rankPoints) m.set(p.rank_label, p);
    return m;
  }, [rankPoints]);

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
        ym: contractYm(p),
        pair: pairLabel(p, carryMode),
      })),
    [rankPoints, carryMode],
  );

  const momBars = useMemo(
    () =>
      rankPoints.map((p) => ({
        x: p.rank_label,
        mom: p.mom_3m != null ? p.mom_3m * 100 : undefined,
        contract: p.contract,
        ym: contractYm(p),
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
        contract: r.contract,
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
    const map = new Map<string, { v: number | null; incomplete?: boolean; contract?: string }>();
    for (const r of rows) {
      map.set(`${r.d}|${r.tenor}`, { v: r.v, incomplete: r.incomplete_forward, contract: r.contract });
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

  const rankTick = (label: string) => {
    const p = rankLookup.get(String(label));
    const ym = contractYm(p);
    return ym ? `${label} ${ym}` : String(label);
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
  const unitAxis = unit === 'ann' ? 'Annualized %' : 'Basis %';
  const unitCaption = unit === 'ann' ? 'annualized' : 'raw basis';
  const spreadCaption =
    spreadSign === 'realised_minus_implied' ? 'RC − IC' : 'IC − RC';
  const formulaLine =
    carryMode === 'consecutive'
      ? unit === 'ann'
        ? 'IC_k = ln(F_{k−1} / F_k) / ΔT · ΔT = Δdays / 365.25 · F1 blank'
        : 'IC_k = (F_{k−1} − F_k) / F_{k−1} · F1 blank'
      : unit === 'ann'
        ? `IC_k = ln(F_ref / F_k) / ΔT · ref = live ${anchor} · ΔT = Δdays / 365.25`
        : `IC_k = (F_ref − F_k) / F_ref · ref = live ${anchor}`;
  const focusPoint = rankPoints.find((p) => p.rank_label === tenorFocus);
  const focusContract = focusPoint?.contract || (panel?.spread_series || []).slice(-1)[0]?.contract || '—';
  const liveAnchor = rankPoints.find((p) => (p.flags || []).includes('anchor'))
    || (carryMode === 'consecutive' ? rankPoints[0] : undefined);
  const yLabel = {
    value: unitAxis,
    angle: -90 as const,
    position: 'insideLeft' as const,
    offset: 4,
    ...AXIS_LABEL,
  };
  const xRankLabel = {
    value: 'F rank · YYMM',
    position: 'insideBottom' as const,
    offset: -18,
    ...AXIS_LABEL,
  };

  return (
    <div className="p-4 space-y-3 min-h-[70vh]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-bold text-[#000066] flex items-center gap-1.5">
            <Layers className="w-4 h-4" /> Carry
          </div>
          <div className="text-[11px] text-slate-500">
            Listed futures · F-rank cross-section · {sourceHint} · latest {latestHint}
            {loading ? ' · loading…' : ''}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {err && <div className="text-[11px] text-[#E20000] max-w-md truncate">{err}</div>}
          <button
            type="button"
            onClick={() => setShowDict((v) => !v)}
            className="text-[11px] px-2 py-1 rounded border border-slate-200 bg-white text-slate-600 hover:bg-slate-50 flex items-center gap-1"
          >
            <Info className="w-3.5 h-3.5" /> Formula Dict
          </button>
        </div>
      </div>

      <div className="bg-[#000066]/[0.04] border border-[#000066]/20 rounded-lg px-3 py-2 text-[12px] text-[#000066] font-mono">
        {formulaLine}
        <span className="text-slate-500"> · {unitCaption} · as-of {asOfUsed}</span>
      </div>

      {showDict && (
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-2 max-h-[280px] overflow-auto text-[11px]">
          {FORMULA_DICT.map((row) => (
            <div key={row.k}>
              <span className="font-bold text-[#000066]">{row.k}: </span>
              <span className="text-slate-600">{row.v}</span>
            </div>
          ))}
        </div>
      )}

      <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-2">
        <div className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Universe</div>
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

        <div className="flex flex-wrap gap-3 items-end pt-1">
          <div className="flex flex-col gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Mode</span>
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
              <option value="1M">1M · 30d</option>
              <option value="3M">3M · 91d</option>
              <option value="roll_to_expiry">Roll to expiry</option>
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Focus</span>
            <select className={selectClass} value={tenorFocus} onChange={(e) => setTenorFocus(e.target.value)}>
              {(focusRanks.length ? focusRanks : RANK_FOCUS).map((t) => {
                const p = rankLookup.get(t);
                return (
                  <option key={t} value={t}>{p ? `${t} ${p.contract}` : t}</option>
                );
              })}
            </select>
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500">Spread</span>
            <select className={selectClass} value={spreadSign} onChange={(e) => setSpreadSign(e.target.value as any)}>
              <option value="realised_minus_implied">RC − IC</option>
              <option value="implied_minus_realised">IC − RC</option>
            </select>
          </label>
        </div>
      </div>

      {multi ? (
        <Section title="1. Cross-section" sub="same F ranks across selected assets">
          <ChartCard
            hero
            title="1.1 Implied carry"
            note={`${carryMode} · ${asOfUsed}`}
            caption={`X = F rank. Y = ${unitAxis}. Each line is one asset’s IC on that rank. Legend = asset id. Contracts differ by asset, so the axis keeps the rank only.`}
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={multiOverlay.rows} margin={CHART_MARGIN}>
                <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                <XAxis
                  dataKey="x"
                  tick={AXIS_TICK}
                  height={42}
                  label={{ value: 'F rank', position: 'insideBottom', offset: -16, ...AXIS_LABEL }}
                />
                <YAxis tick={AXIS_TICK} unit="%" width={74} label={yLabel} />
                <Tooltip contentStyle={{ fontSize: 11 }} />
                <Legend verticalAlign="top" align="right" height={20} wrapperStyle={LEGEND_STYLE} />
                <ReferenceLine y={0} stroke={MUTED} />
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
        </Section>
      ) : (
        <>
          <Section
            title="1. Cross-section"
            sub={`${primary} · as-of ${asOfUsed}${liveAnchor ? ` · live anchor ${liveAnchor.rank_label} ${liveAnchor.contract}` : ''}`}
          >
            <RankStrip points={rankPoints} focus={tenorFocus} onPick={pickFocus} />
            <ChartCard
              hero
              title="1.1 Implied carry"
              note={`${primary} · ${asOfUsed}`}
              caption={
                carryMode === 'consecutive'
                  ? `X = F rank and that day’s YYMM. Y = ${unitAxis}. Line = IC_k = ln(F_{k−1}/F_k)/ΔT. F1 is the front contract and has no IC.`
                  : `X = F rank and that day’s YYMM. Y = ${unitAxis}. Line = IC_k = ln(F_ref/F_k)/ΔT versus the live anchor.`
              }
            >
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={rankChartData} margin={CHART_MARGIN}>
                  <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                  <XAxis
                    dataKey="x"
                    tick={AXIS_TICK}
                    tickFormatter={rankTick}
                    interval={0}
                    angle={-28}
                    textAnchor="end"
                    height={58}
                    padding={{ left: 16, right: 16 }}
                    label={xRankLabel}
                  />
                  <YAxis tick={AXIS_TICK} unit="%" width={74} label={yLabel} />
                  <Tooltip contentStyle={{ fontSize: 11 }} />
                  <Legend verticalAlign="top" align="right" height={20} wrapperStyle={LEGEND_STYLE} />
                  <ReferenceLine y={0} stroke={MUTED} />
                  <Line type="monotone" dataKey="implied" name="Implied IC" stroke={NAVY} strokeWidth={2} connectNulls={false} />
                </LineChart>
              </ResponsiveContainer>
            </ChartCard>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              <ChartCard
                tall
                title="1.2 Implied vs Realised"
                note={`${horizon} · ${spreadCaption}`}
                caption={`Same F ranks as 1.1. Navy = IC. Red = RC over ${horizon} on the same two codes. Gold bars = ${spreadCaption}. Y = ${unitAxis}.`}
              >
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={rankChartData} margin={CHART_MARGIN}>
                    <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                    <XAxis
                      dataKey="x"
                      tick={AXIS_TICK}
                      tickFormatter={rankTick}
                      interval={0}
                      angle={-28}
                      textAnchor="end"
                      height={58}
                      padding={{ left: 16, right: 16 }}
                      label={xRankLabel}
                    />
                    <YAxis tick={AXIS_TICK} unit="%" width={74} label={yLabel} />
                    <Tooltip contentStyle={{ fontSize: 11 }} />
                    <Legend verticalAlign="top" align="right" height={20} wrapperStyle={LEGEND_STYLE} />
                    <ReferenceLine y={0} stroke={MUTED} />
                    <Line type="monotone" dataKey="implied" name="Implied IC" stroke={NAVY} strokeWidth={2} connectNulls={false} />
                    <Line type="monotone" dataKey="realised" name="Realised RC" stroke={RED} strokeWidth={2} connectNulls={false} />
                    <Bar dataKey="spread" name={`Spread ${spreadCaption}`} fill={GOLD} opacity={0.45} />
                  </ComposedChart>
                </ResponsiveContainer>
              </ChartCard>
              <ChartCard
                tall
                title="1.3 3M momentum"
                note="L = 63 sessions"
                caption={`Same F ranks as 1.1. Bar = IC_k(t) − IC_k(t−63). Navy = carry widened. Red = carry narrowed. Y = ${unitAxis}.`}
              >
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={momBars} margin={CHART_MARGIN}>
                    <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                    <XAxis
                      dataKey="x"
                      tick={AXIS_TICK}
                      tickFormatter={rankTick}
                      interval={0}
                      angle={-28}
                      textAnchor="end"
                      height={58}
                      padding={{ left: 16, right: 16 }}
                      label={xRankLabel}
                    />
                    <YAxis tick={AXIS_TICK} unit="%" width={74} label={{ ...yLabel, value: 'Δ IC %' }} />
                    <Tooltip contentStyle={{ fontSize: 11 }} />
                    <Legend verticalAlign="top" align="right" height={20} wrapperStyle={LEGEND_STYLE} />
                    <ReferenceLine y={0} stroke={MUTED} />
                    <Bar dataKey="mom" name="Δ IC (3M)">
                      {momBars.map((r, i) => (
                        <Cell
                          key={i}
                          fill={r.mom == null ? '#e2e8f0' : r.mom >= 0 ? NAVY : RED}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </ChartCard>
            </div>
            {curve && 'best_mom_contract' in curve && (
              <p className="text-[10px] text-slate-500">
                Widest Δ IC: <span className="font-mono text-[#000066]">{curve.best_mom_contract || '—'}</span>
                {' · '}
                Narrowest: <span className="font-mono text-[#E20000]">{(curve as any).worst_mom_contract || '—'}</span>
              </p>
            )}
          </Section>

          <Section title="1.4 Snapshot" sub="one row per F rank · click a row to set focus">
            <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
              <div className="overflow-auto max-h-72">
                <table className="min-w-full text-[10px]">
                  <thead className="sticky top-0 bg-slate-50 text-slate-500 uppercase tracking-wide">
                    <tr>
                      {([
                        ['rank', 'F'],
                        ['contract', 'Contract'],
                        ['expiry', 'Expiry'],
                        ['F', 'Close'],
                        ['F_ref', 'Ref close'],
                        ['delta_t', 'ΔT yr'],
                        ['implied_carry', 'IC'],
                        ['realised_carry', 'RC'],
                        ['spread', 'Spread'],
                        ['mom_3m', 'Mom 3M'],
                      ] as const).map(([k, label]) => (
                        <th
                          key={k}
                          className="px-2 py-1 text-left cursor-pointer select-none font-bold"
                          onClick={() => toggleSort(k as keyof CarryPoint)}
                        >
                          {label}{sortKey === k ? (sortDir === 'asc' ? ' ↑' : ' ↓') : ''}
                        </th>
                      ))}
                      <th className="px-2 py-1 text-left font-bold">Pair</th>
                      <th className="px-2 py-1 text-left font-bold">Flags</th>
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
          </Section>
        </>
      )}

      {!multi && (
        <Section
          title="2. Rank history"
          sub={`${tenorFocus} · ${focusContract} · ${start} → ${end}`}
        >
          <div className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-bold text-[#000066]">
                2.1 {tenorFocus} history
              </div>
              <div className="flex flex-wrap gap-2 items-center">
                <Seg
                  options={[
                    { id: 'chart', label: 'Chart' },
                    { id: 'heatmap', label: 'Heatmap' },
                    { id: 'table', label: 'Table' },
                  ]}
                  value={histView}
                  onChange={(id) => setHistView(id as 'chart' | 'heatmap' | 'table')}
                />
                {histView === 'heatmap' && (
                  <Seg
                    options={[
                      { id: 'implied', label: 'IC' },
                      { id: 'realised', label: 'RC' },
                      { id: 'spread', label: 'Spread' },
                    ]}
                    value={heatMetric}
                    onChange={(id) => setHeatMetric(id as 'implied' | 'realised' | 'spread')}
                  />
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2">
              <Kpi label="Latest front" value={pct(kpis.latest_front_carry as number)} hint="first non-blank IC" />
              <Kpi label="Best rank" value={String(kpis.best_carry_tenor ?? '—')} hint="max IC on latest day" />
              <Kpi label="Avg IC" value={pct(kpis.avg_implied as number)} hint={`${tenorFocus} complete days`} />
              <Kpi label="Avg RC" value={pct(kpis.avg_realised as number)} hint={`${tenorFocus} complete days`} />
              <Kpi label="Avg spread" value={pct(kpis.avg_spread as number)} hint={spreadCaption} />
              <Kpi
                label="Hit rate"
                value={kpis.hit_rate != null ? `${(Number(kpis.hit_rate) * 100).toFixed(1)}%` : '—'}
                hint="RC ≥ IC"
              />
            </div>

            {histView === 'chart' ? (
              <>
                <p className="text-[10px] text-slate-500 leading-snug">
                  X = trade date. Y = {unitAxis}. Navy = IC of {tenorFocus}. Red = RC of the two codes held that day. Gold = {spreadCaption}. Focus contract on the latest day: {focusContract}.
                </p>
                <ChartZoomFrame data={seriesData as any} yKeys={['implied', 'realised', 'spread']} height={320} dateKey="d">
                  {(win) => (
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart data={win.data} margin={CHART_MARGIN}>
                        <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                        <XAxis
                          dataKey="d"
                          tick={{ fontSize: 9, fill: AXIS }}
                          minTickGap={40}
                          height={42}
                          label={{ value: 'Trade date', position: 'insideBottom', offset: -16, ...AXIS_LABEL }}
                        />
                        <YAxis domain={win.yDomain ?? ['auto', 'auto']} allowDataOverflow tick={AXIS_TICK} unit="%" width={74} label={yLabel} />
                        <Tooltip contentStyle={{ fontSize: 11 }} />
                        <Legend verticalAlign="top" align="right" height={20} wrapperStyle={LEGEND_STYLE} />
                        <ReferenceLine y={0} stroke={MUTED} />
                        <Area type="monotone" dataKey="spread" name={`Spread ${spreadCaption}`} fill={GOLD} stroke={GOLD} fillOpacity={0.25} connectNulls />
                        <Line type="monotone" dataKey="implied" name="Implied IC" stroke={NAVY} dot={false} strokeWidth={2} connectNulls />
                        <Line type="monotone" dataKey="realised" name="Realised RC" stroke={RED} dot={false} strokeWidth={2} connectNulls />
                      </ComposedChart>
                    </ResponsiveContainer>
                  )}
                </ChartZoomFrame>
              </>
            ) : histView === 'heatmap' ? (
              <div className="overflow-auto max-h-96 border border-slate-100 rounded">
                <table className="text-[9px] border-collapse">
                  <thead className="sticky top-0 bg-white z-10">
                    <tr>
                      <th className="px-1 py-1 text-left text-slate-500">Date \\ F</th>
                      {heatMatrix.tenors.map((tn) => {
                        const latest = rankLookup.get(tn);
                        return (
                          <th
                            key={tn}
                            title={latest ? `${tn} today = ${latest.contract}` : tn}
                            className={`px-1 py-1 text-center font-mono cursor-pointer ${
                              tn === tenorFocus ? 'text-[#000066] font-bold' : 'text-slate-500'
                            }`}
                            onClick={() => pickFocus(tn)}
                          >
                            <div>{tn}</div>
                            <div className="text-[8px] font-normal text-slate-400">{contractYm(latest) || '—'}</div>
                          </th>
                        );
                      })}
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
                              title={`${d} ${tn} ${cell?.contract || ''}: ${pct(v)}${cell?.incomplete ? ' [incomplete_forward]' : ''}`}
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
                  Column head = F rank and today’s YYMM. Hover a cell for that day’s contract. Gold dot = incomplete_forward. Navy positive / red negative {heatMetric} ({unitCaption} %).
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
                      <th className="px-2 py-1 text-left">IC</th>
                      <th className="px-2 py-1 text-left">RC</th>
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
        </Section>
      )}
    </div>
  );
};

export default CarryView;
