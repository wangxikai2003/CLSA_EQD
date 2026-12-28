/**
 * Carry research terminal — listed futures only.
 * Does not import synth-tenors / continuous helpers.
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip,
  Legend, ResponsiveContainer, ReferenceLine, ScatterChart, Scatter, Cell,
} from 'recharts';
import { Download, Info } from 'lucide-react';
import {
  fetchCarryUniverse,
  fetchCarryOverview,
  fetchCarryResearchCurve,
  fetchCarryRollYield,
  fetchCarryCalendarSpread,
  fetchCarryMomentum,
  CarryMode,
  CarryInstrument,
  CarryResearchCurve,
  CarryOverviewResponse,
  CarryRollYieldResponse,
  CarryCalendarSpreadResponse,
  CarryMomentumResponse,
} from '../../services/api_v1/carry';
import ChartZoomFrame from './ChartZoomFrame';
import { useSyncAgentContext } from '../../hooks/useSyncAgentContext';
import { BRAND, CHART_AXIS, CHART_GRID, CHART_TOOLTIP, seriesColor, UI } from '../../utils/brand';

type SectionId =
  | 'overview'
  | 'curve'
  | 'roll'
  | 'spreads'
  | 'momentum'
  | 'seasonality'
  | 'fundamental'
  | 'equity'
  | 'strategy';

type GlobalParams = {
  asset: string;
  asOf: string;
  start: string;
  end: string;
  carryMode: CarryMode;
  anchor: string;
  unit: 'ann' | 'basis';
};

const SECTIONS: { id: SectionId; label: string; later?: boolean }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'curve', label: 'Curve & Implied Carry' },
  { id: 'roll', label: 'Roll Yield' },
  { id: 'spreads', label: 'Calendar Spreads' },
  { id: 'momentum', label: 'Carry Momentum' },
  { id: 'seasonality', label: 'Seasonality', later: true },
  { id: 'fundamental', label: 'Fundamental Drivers', later: true },
  { id: 'equity', label: 'Equity Carry', later: true },
  { id: 'strategy', label: 'Strategy & Backtesting', later: true },
];

const LOOKBACKS = [21, 63, 126, 252];

const selectClass = `${UI.input} px-2 py-1 text-xs`;
const AXIS_TICK = { fontSize: 10, fill: CHART_AXIS };

function paddedDomain(values: Array<number | null | undefined>, pad = 0.08, includeZero = false): [number, number] {
  const xs = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (includeZero) xs.push(0);
  if (!xs.length) return [0, 1];
  let lo = Math.min(...xs);
  let hi = Math.max(...xs);
  if (lo === hi) {
    const bump = Math.abs(lo) * 0.01 || 1;
    lo -= bump;
    hi += bump;
  }
  const span = hi - lo;
  return [lo - span * pad, hi + span * pad];
}

function rowDomain(
  rows: Record<string, unknown>[],
  keys: string[],
  includeZero = false,
): [number, number] {
  const vals: Array<number | null> = [];
  for (const row of rows) {
    for (const key of keys) {
      const v = row[key];
      vals.push(typeof v === 'number' ? v : null);
    }
  }
  return paddedDomain(vals, 0.1, includeZero);
}

function shortDate(value?: string | null): string {
  if (!value) return '';
  return value.replace(/\d{4}-(\d{2}-\d{2})/g, '$1');
}

const RankDateTick: React.FC<{
  x?: number | string;
  y?: number | string;
  payload?: { value?: string | number };
  rows: { key: string | number; rank?: string | null; date?: string | null }[];
  dense?: boolean;
}> = ({ x = 0, y = 0, payload, rows, dense = false }) => {
  const row = rows.find((r) => String(r.key) === String(payload?.value));
  if (!row) return null;
  const date = dense ? shortDate(row.date) : (row.date || '');
  if (dense) {
    return (
      <g transform={`translate(${x},${y})`}>
        <text transform="rotate(-42)" textAnchor="end" fontSize={8}>
          <tspan x={0} dy={10} fill={BRAND.blue} fontWeight={700}>{row.rank || ''}</tspan>
          <tspan x={0} dy={10} fill={CHART_AXIS}>{date}</tspan>
        </text>
      </g>
    );
  }
  return (
    <g transform={`translate(${x},${y})`}>
      <text textAnchor="middle" fill={BRAND.blue} fontSize={10} fontWeight={700} dy={12}>{row.rank || ''}</text>
      <text textAnchor="middle" fill={CHART_AXIS} fontSize={9} dy={24}>{date}</text>
    </g>
  );
};

function localISO(d = new Date()): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function monthsAgoISO(n: number): string {
  const d = new Date();
  d.setMonth(d.getMonth() - n);
  return localISO(d);
}

function pct(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

function num(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function px(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

const Kpi: React.FC<{ label: string; value: string; hint?: string; tone?: 'pos' | 'neg' | 'plain' }> = ({
  label, value, hint, tone = 'plain',
}) => (
  <div className={`${UI.card} px-3 py-2 shadow-sm min-w-[140px]`}>
    <div className="text-[10px] uppercase tracking-wide text-slate-500 font-bold">{label}</div>
    <div className={`text-xl tabular-nums ${tone === 'neg' ? UI.neg : UI.pos}`}>{value}</div>
    {hint ? <div className="text-[10px] text-slate-500 mt-0.5 leading-snug">{hint}</div> : null}
  </div>
);

const Def: React.FC<{ title: string; formula: string; extra?: string }> = ({ title, formula, extra }) => (
    <div className="text-[10px] text-slate-500 leading-snug border-l-2 pl-2" style={{ borderColor: BRAND.yellow }}>
    <span className={UI.title}>{title}</span>
    <span className="font-mono"> · {formula}</span>
    {extra ? <span> · {extra}</span> : null}
  </div>
);

const Unavailable: React.FC<{ title: string; reason: string }> = ({ title, reason }) => (
  <div className={`${UI.card} p-4`}>
    <div className={`text-xs ${UI.title}`}>{title}</div>
    <div className="mt-1 text-xs text-slate-600">{reason}</div>
    <div className={`mt-2 text-[10px] uppercase tracking-wide ${UI.neg}`}>Unavailable</div>
  </div>
);

function downloadCsv(filename: string, rows: Record<string, unknown>[]) {
  if (!rows.length) return;
  const keys = Object.keys(rows[0]);
  const esc = (v: unknown) => {
    const s = v == null ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const body = [keys.join(','), ...rows.map((r) => keys.map((k) => esc(r[k])).join(','))].join('\n');
  const blob = new Blob([body], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

const CarryView: React.FC = () => {
  const [universe, setUniverse] = useState<CarryInstrument[]>([]);
  const [section, setSection] = useState<SectionId>('overview');
  const [showDict, setShowDict] = useState(false);

  const initial: GlobalParams = {
    asset: 'IF',
    asOf: localISO(),
    start: monthsAgoISO(12),
    end: localISO(),
    carryMode: 'consecutive',
    anchor: 'F1',
    unit: 'ann',
  };
  const [draft, setDraft] = useState<GlobalParams>(initial);
  const [applied, setApplied] = useState<GlobalParams>(initial);

  const [near, setNear] = useState('');
  const [far, setFar] = useState('');
  const [lookback, setLookback] = useState(63);
  const [rollDte, setRollDte] = useState(5);
  const [holdDays, setHoldDays] = useState(21);
  const [direction, setDirection] = useState<'long_near_short_far' | 'short_near_long_far'>('long_near_short_far');
  const [qtyNear, setQtyNear] = useState(1);
  const [qtyFar, setQtyFar] = useState(1);

  const [curve, setCurve] = useState<CarryResearchCurve | null>(null);
  const [overview, setOverview] = useState<CarryOverviewResponse | null>(null);
  const [roll, setRoll] = useState<CarryRollYieldResponse | null>(null);
  const [spread, setSpread] = useState<CarryCalendarSpreadResponse | null>(null);
  const [momentum, setMomentum] = useState<CarryMomentumResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    fetchCarryUniverse(ac.signal)
      .then((u) => {
        if (ac.signal.aborted) return;
        const list = u.instruments || [];
        setUniverse(list);
        const ready = list.filter((i) => i.status === 'available');
        if (ready.length && !ready.some((i) => i.id === applied.asset)) {
          const next = { ...applied, asset: ready[0].id };
          setDraft(next);
          setApplied(next);
        }
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError') return;
        setErr(String(e));
      });
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const availableIds = useMemo(
    () => universe.filter((i) => i.status === 'available').map((i) => i.id),
    [universe],
  );

  const contracts = curve?.contracts || [];

  useEffect(() => {
    if (!applied.asset) return;
    const ac = new AbortController();
    setLoading(true);
    setErr(null);

    const curveP = fetchCarryResearchCurve(
      {
        asset: applied.asset,
        as_of_date: applied.asOf,
        carry_mode: applied.carryMode,
        anchor: applied.anchor,
        unit: applied.unit,
      },
      ac.signal,
    );

    const later = SECTIONS.find((s) => s.id === section)?.later;
    const sectionP: Promise<unknown> = later
      ? Promise.resolve(null)
      : section === 'overview'
        ? fetchCarryOverview(
            {
              asset: applied.asset,
              as_of_date: applied.asOf,
              start_date: applied.start,
              end_date: applied.end,
              carry_mode: applied.carryMode,
              anchor: applied.anchor,
              unit: applied.unit,
              lookback,
              assets: availableIds.join(','),
            },
            ac.signal,
          )
        : section === 'roll'
          ? fetchCarryRollYield(
              {
                asset: applied.asset,
                as_of_date: applied.asOf,
                start_date: applied.start,
                end_date: applied.end,
                roll_dte: rollDte,
                horizon: '1M',
                unit: applied.unit,
              },
              ac.signal,
            )
          : section === 'spreads'
            ? fetchCarryResearchCurve(
                {
                  asset: applied.asset,
                  as_of_date: applied.asOf,
                  carry_mode: applied.carryMode,
                  anchor: applied.anchor,
                  unit: applied.unit,
                },
                ac.signal,
              ).then((snap) => {
                const listed = snap.contracts || [];
                const codes = listed.map((x) => x.contract);
                const sug = snap.suggested_pair;
                const n = near && codes.includes(near) ? near : (sug?.near_contract || listed[0]?.contract);
                const f = far && codes.includes(far) ? far : (sug?.far_contract || listed[1]?.contract);
                return fetchCarryCalendarSpread(
                  {
                    asset: applied.asset,
                    as_of_date: applied.asOf,
                    start_date: applied.start,
                    end_date: applied.end,
                    near: n || undefined,
                    far: f || undefined,
                    direction,
                    qty_near: qtyNear,
                    qty_far: qtyFar,
                    horizon_days: holdDays,
                  },
                  ac.signal,
                );
              })
            : section === 'momentum'
              ? fetchCarryResearchCurve(
                  {
                    asset: applied.asset,
                    as_of_date: applied.asOf,
                    carry_mode: applied.carryMode,
                    anchor: applied.anchor,
                    unit: applied.unit,
                  },
                  ac.signal,
                ).then((snap) => {
                  const listed = snap.contracts || [];
                  const codes = listed.map((x) => x.contract);
                  const sug = snap.suggested_pair;
                  const n = near && codes.includes(near) ? near : (sug?.near_contract || listed[0]?.contract);
                  const f = far && codes.includes(far) ? far : (sug?.far_contract || listed[1]?.contract);
                  return fetchCarryMomentum(
                    {
                      asset: applied.asset,
                      as_of_date: applied.asOf,
                      start_date: applied.start,
                      end_date: applied.end,
                      near: n || undefined,
                      far: f || undefined,
                      lookback,
                      unit: applied.unit,
                    },
                    ac.signal,
                  );
                })
              : Promise.resolve(null);

    Promise.all([curveP, sectionP])
      .then(([c, s]) => {
        if (ac.signal.aborted) return;
        setCurve(c);
        const listed = c.contracts || [];
        const codes = listed.map((x) => x.contract);
        if ((section === 'spreads' || section === 'momentum') && codes.length >= 2) {
          const sug = c.suggested_pair;
          setNear((prev) => (prev && codes.includes(prev) ? prev : (sug?.near_contract || listed[0].contract)));
          setFar((prev) => (prev && codes.includes(prev) ? prev : (sug?.far_contract || listed[1].contract)));
        }
        if (section === 'overview') setOverview(s as CarryOverviewResponse);
        if (section === 'roll') setRoll(s as CarryRollYieldResponse);
        if (section === 'spreads') setSpread(s as CarryCalendarSpreadResponse);
        if (section === 'momentum') setMomentum(s as CarryMomentumResponse);
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setErr(String(e));
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, [
    applied,
    section,
    lookback,
    rollDte,
    holdDays,
    direction,
    qtyNear,
    qtyFar,
    section === 'spreads' || section === 'momentum' ? near : '',
    section === 'spreads' || section === 'momentum' ? far : '',
    availableIds.join(','),
  ]);

  useSyncAgentContext({
    viewName: 'Carry',
    moduleTag: 'general' as any,
    activeRunId: null,
    focusTarget: applied.asset,
    activeParams: {
      section,
      asset: applied.asset,
      as_of: applied.asOf,
      start: applied.start,
      end: applied.end,
      carry_mode: applied.carryMode,
      unit: applied.unit,
      near,
      far,
      lookback,
    },
    kpiSummary: {
      implied_carry: overview?.kpis?.implied_carry ?? null,
      percentile: overview?.kpis?.percentile ?? null,
      regime: overview?.kpis?.regime ?? null,
    },
  });

  const apply = () => setApplied({ ...draft });

  const curveChart = (contracts || []).map((p) => ({
    expiry: p.expiry,
    dte: p.dte,
    close: p.close,
    contract: p.contract,
    rank: p.rank_label,
    implied: p.implied_carry,
    basis: p.price_basis,
  }));

  const displayCurve = (curve?.display_curve?.length ? curve.display_curve : curveChart).map((p: any) => ({
    dte: p.dte,
    expiry: p.expiry,
    close: p.close,
    contract: p.contract,
    rank: p.rank_label || p.rank,
    interpolated: Boolean(p.interpolated),
  }));

  const cmChart = (curve?.constant_maturity || []).map((p) => ({
    tenor: `${p.tenor_m}M`,
    tenor_m: p.tenor_m,
    price: p.price,
    implied: p.implied_carry,
    flag: p.flag,
  }));

  const displayValue = (ic?: number | null, basis?: number | null) =>
    applied.unit === 'basis' ? pct(basis) : pct(ic);

  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className={UI.title}>Carry Research</h2>
        <span className={UI.subtitle}>挂牌期货 close · ACT/365.25 · 正值 implied carry = backwardation</span>
        <button
          type="button"
          onClick={() => setShowDict((v) => !v)}
          className={`ml-auto text-[10px] ${UI.title} flex items-center gap-1`}
        >
          <Info size={12} /> 定义
        </button>
      </div>

      {showDict && (
        <div className={`${UI.card} p-3 grid gap-2 md:grid-cols-2`}>
          <Def title="Implied carry" formula="IC = ln(F_near / F_far) / ΔT" extra="年化对数斜率；正值表示近月更贵" />
          <Def title="Price basis" formula="(F_near − F_far) / F_near" extra="非年化，与 IC 分字段" />
          <Def title="Fixed-pair relative return" formula="ln(F_near,exit/F_near,entry) − ln(F_far,exit/F_far,entry)" extra="同一对合约代码持有；不是 long roll yield" />
          <Def title="Theoretical long roll yield" formula="≈ ln(F_near/F_far)/ΔT" extra="冻结曲线下的时间流逝项" />
          <Def title="Calendar spread" formula="F_near − F_far 与 ln(F_near/F_far) 分开" />
          <Def title="Fixed-pair momentum" formula="IC_pair(t) − IC_pair(t−L)" extra="L = 21/63/126/252 个交易日；跟踪合约代码而非 F-rank" />
          <Def title="到期日" formula="estimated" extra="权益第三个周五，商品月末；库内没有真实最后交易日" />
          <Def title="常期限" formula="期限插值，不外推" extra="超出挂牌曲线则 coverage 不足" />
        </div>
      )}

      <div className={`${UI.card} p-3 flex flex-wrap gap-2 items-end`}>
        <label className="text-[10px] font-bold text-slate-500">
          品种
          <select
            className={`${selectClass} block mt-0.5`}
            value={draft.asset}
            onChange={(e) => setDraft({ ...draft, asset: e.target.value })}
          >
            {universe.map((i) => (
              <option key={i.id} value={i.id} disabled={i.status !== 'available'}>
                {i.id} · {i.name}{i.status !== 'available' ? ` (${i.status})` : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          As-of
          <input type="date" className={`${selectClass} block mt-0.5`} value={draft.asOf} onChange={(e) => setDraft({ ...draft, asOf: e.target.value })} />
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          起始
          <input type="date" className={`${selectClass} block mt-0.5`} value={draft.start} onChange={(e) => setDraft({ ...draft, start: e.target.value })} />
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          结束
          <input type="date" className={`${selectClass} block mt-0.5`} value={draft.end} onChange={(e) => setDraft({ ...draft, end: e.target.value })} />
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          口径
          <select className={`${selectClass} block mt-0.5`} value={draft.carryMode} onChange={(e) => setDraft({ ...draft, carryMode: e.target.value as CarryMode })}>
            <option value="consecutive">Consecutive</option>
            <option value="vs_anchor">Vs anchor</option>
          </select>
        </label>
        {draft.carryMode === 'vs_anchor' && (
          <label className="text-[10px] font-bold text-slate-500">
            Anchor
            <select className={`${selectClass} block mt-0.5`} value={draft.anchor} onChange={(e) => setDraft({ ...draft, anchor: e.target.value })}>
              {['F1', 'F2', 'F3'].map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
        )}
        <label className="text-[10px] font-bold text-slate-500">
          单位
          <select className={`${selectClass} block mt-0.5`} value={draft.unit} onChange={(e) => setDraft({ ...draft, unit: e.target.value as 'ann' | 'basis' })}>
            <option value="ann">年化对数斜率</option>
            <option value="basis">非年化 price basis</option>
          </select>
        </label>
        <button type="button" onClick={apply} className={`${UI.btnPrimary} px-3 py-1.5 text-xs`}>Apply</button>
        {loading ? <span className="text-[10px] text-slate-400">加载中…</span> : null}
      </div>

      <div className="flex flex-wrap gap-1">
        <div className={UI.segmentWrap}>
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setSection(s.id)}
            className={`text-[10px] px-2.5 py-1 rounded ${section === s.id ? UI.segmentOn : UI.segmentOff}`}
          >
            {s.label}{s.later ? ' · later' : ''}
          </button>
        ))}
        </div>
      </div>

      {err ? <div className={`text-xs ${UI.neg}`}>{err}</div> : null}
      {applied.carryMode === 'vs_anchor' && curve?.live_anchor?.shifted ? (
        <div className="text-[10px] px-2 py-1 rounded" style={{ color: BRAND.blue, backgroundColor: BRAND.yellow }}>
          请求锚 {curve.live_anchor.requested_anchor} 的估算 DTE &lt; 5，实际锚改为 {curve.live_anchor.rank_label} · {curve.live_anchor.contract}
        </div>
      ) : null}

      {SECTIONS.find((s) => s.id === section)?.later && (
        <Unavailable
          title={SECTIONS.find((s) => s.id === section)?.label || ''}
          reason="本轮未实现。本地缺少季节样本处理、库存/仓储/持仓、分红日程，以及完整策略回测所需的成本与样本内外设计。页面不展示伪造结果。"
        />
      )}

      {section === 'overview' && overview && (
        <OverviewPage overview={overview} unit={applied.unit} displayValue={displayValue} />
      )}
      {section === 'curve' && curve && (
        <CurvePage curve={curve} curveChart={curveChart} displayCurve={displayCurve} cmChart={cmChart} unit={applied.unit} />
      )}
      {section === 'roll' && (
        <RollPage
          roll={roll}
          rollDte={rollDte}
          setRollDte={setRollDte}
          unit={applied.unit}
        />
      )}
      {section === 'spreads' && (
        <SpreadPage
          contracts={contracts}
          near={near}
          far={far}
          setNear={setNear}
          setFar={setFar}
          direction={direction}
          setDirection={setDirection}
          qtyNear={qtyNear}
          qtyFar={qtyFar}
          setQtyNear={setQtyNear}
          setQtyFar={setQtyFar}
          holdDays={holdDays}
          setHoldDays={setHoldDays}
          spread={spread}
        />
      )}
      {section === 'momentum' && (
        <MomentumPage
          contracts={contracts}
          near={near}
          far={far}
          setNear={setNear}
          setFar={setFar}
          lookback={lookback}
          setLookback={setLookback}
          momentum={momentum}
          unit={applied.unit}
        />
      )}
    </div>
  );
};

const OverviewPage: React.FC<{
  overview: CarryOverviewResponse;
  unit: 'ann' | 'basis';
  displayValue: (ic?: number | null, basis?: number | null) => string;
}> = ({ overview, unit, displayValue }) => {
  if (overview.status && overview.status !== 'ok') {
    return <Unavailable title="Overview" reason={overview.reason || overview.status} />;
  }
  const k = overview.kpis || {};
  const icTone = (k.implied_carry ?? 0) < 0 ? 'neg' : 'plain';
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Kpi
          label={unit === 'basis' ? 'Front-pair price basis' : 'Front-pair implied carry'}
          value={displayValue(k.implied_carry, k.price_basis)}
          hint={`${overview.pair?.near_contract} / ${overview.pair?.far_contract} · ΔT ${num(overview.pair?.delta_t, 3)}`}
          tone={icTone}
        />
        <Kpi label="历史分位" value={k.percentile == null ? '—' : `${(k.percentile * 100).toFixed(0)}%`} hint={`样本 ${k.sample_size ?? '—'}${k.insufficient_history ? ' · 该合约对重叠交易日不足 60，分位仅供参考' : ''}`} />
        <Kpi label="Z-score" value={num(k.zscore)} hint="相对所选窗口均值与标准差" />
        <Kpi label={`固定对动量 ${k.momentum_lookback ?? 63}D`} value={pct(k.momentum)} hint="同一对合约代码 IC(t)−IC(t−L)" tone={(k.momentum ?? 0) < 0 ? 'neg' : 'plain'} />
        <Kpi label="曲线状态" value={k.regime || '—'} hint="front-pair IC>0 backwardation；IC<0 contango" />
      </div>
      <Def title="Implied carry" formula="IC = ln(F_near/F_far)/ΔT" extra="分位与 z-score 用同一合约对在窗口内的历史" />
      <Unavailable title="Seasonally adjusted carry" reason={overview.seasonally_adjusted_carry?.reason || 'Seasonal adjustment is not implemented.'} />
      {overview.alerts?.length ? (
        <div className={`${UI.card} p-3 space-y-1`}>
          {overview.alerts.map((a) => (
            <div key={a.id} className={`text-xs ${UI.title}`}>{a.text}</div>
          ))}
        </div>
      ) : null}
      <div className={`${UI.card} p-3`}>
        <div className={`text-xs ${UI.title} mb-1`}>数据质量</div>
        <div className="text-[11px] text-slate-600">
          到期日均为估算 · 最新行情 {overview.data_quality?.latest_date || '—'} · 合约数 {overview.data_quality?.n_contracts ?? '—'}
          {overview.data_quality?.stale_vs_requested ? ' · 请求日晚于本地最新日，已回退到可用 as-of' : ''}
        </div>
      </div>
      <div className={`${UI.card} p-3 overflow-x-auto`}>
        <div className={`text-xs ${UI.title} mb-1`}>跨品种分位（同一口径，不比较原始 carry 水平）</div>
        <table className="w-full text-[11px]">
          <thead>
            <tr className="text-left text-slate-500">
              <th className="py-1">品种</th>
              <th>合约对</th>
              <th>分位</th>
              <th>Z</th>
              <th>动量</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {(overview.ranking || []).map((r) => (
              <tr key={r.asset} className="border-t border-slate-100">
                <td className={`py-1 ${UI.title}`}>{r.asset}</td>
                <td className="font-mono">{r.pair || '—'}</td>
                <td>{r.percentile == null ? '—' : `${(r.percentile * 100).toFixed(0)}%`}</td>
                <td>{num(r.zscore)}</td>
                <td>{pct(r.momentum)}</td>
                <td>{r.status}{r.insufficient_history ? ' · short sample' : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

const CurvePage: React.FC<{
  curve: CarryResearchCurve;
  curveChart: Record<string, unknown>[];
  displayCurve: Record<string, unknown>[];
  cmChart: Record<string, unknown>[];
  unit: 'ann' | 'basis';
}> = ({ curve, curveChart, displayCurve, cmChart, unit }) => {
  if (curve.status && curve.status !== 'ok') {
    return <Unavailable title="Curve" reason={curve.reason || curve.status || 'empty'} />;
  }
  const listedTicks = curveChart.map((p) => ({
    key: Number(p.dte),
    rank: String(p.rank || ''),
    date: String(p.expiry || ''),
  }));
  const barTicks = curveChart.map((p) => ({
    key: String(p.contract),
    rank: String(p.rank || ''),
    date: String(p.expiry || ''),
  }));
  const denseTicks = listedTicks.length > 8;
  const closeDomain = paddedDomain(displayCurve.map((p) => Number(p.close)));
  const carryDomain = paddedDomain(
    curveChart.map((p) => {
      const v = unit === 'basis' ? p.basis : p.implied;
      return typeof v === 'number' ? v : null;
    }),
    0.12,
    true,
  );
  const cmDomain = paddedDomain(cmChart.map((p) => (p.price == null ? null : Number(p.price))));
  return (
    <div className="space-y-3">
      <Def title="远期曲线" formula="横轴 = 剩余期限 DTE；刻度同时标 F-rank 和估算到期日" extra="挂牌点之间按期限插值连线，不新增合约，也不外推" />
      <div className={`${UI.card} p-3`}>
        <div className={`text-xs ${UI.title} mb-1`}>
          Forward curve · {curve.asset} · {curve.as_of_date} · 挂牌 {curve.n_listed ?? curveChart.length} 张
        </div>
        <p className={UI.subtitle}>
          IF / IH / IM 每个交易日通常只有 4 张挂牌合约。商品曲线会画出当日全部挂牌月份。中间点是插值，不是新合约。
        </p>
        <div className="h-[360px]">
          <ResponsiveContainer>
            <LineChart data={displayCurve} margin={{ top: 8, right: 16, left: 12, bottom: denseTicks ? 28 : 40 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
              <XAxis
                dataKey="dte"
                type="number"
                domain={['dataMin', 'dataMax']}
                ticks={listedTicks.map((t) => t.key)}
                interval={0}
                tick={(props) => <RankDateTick {...props} rows={listedTicks} dense={denseTicks} />}
                height={denseTicks ? 64 : 48}
                label={{ value: 'Days to estimated expiry · F-rank / expiry', position: 'insideBottom', offset: denseTicks ? -18 : -22, fontSize: 11, fill: BRAND.ink }}
              />
              <YAxis
                domain={closeDomain}
                tick={AXIS_TICK}
                width={56}
                tickFormatter={(v) => px(Number(v), 0)}
                label={{ value: 'Close', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }}
              />
              <Tooltip
                contentStyle={CHART_TOOLTIP}
                formatter={(v: any, _n: any, p: any) => [
                  px(Number(v)),
                  p?.payload?.interpolated ? 'interpolated' : `${p?.payload?.rank || ''} ${p?.payload?.contract || ''}`,
                ]}
                labelFormatter={(dte) => `DTE ${dte}`}
              />
              <Line
                dataKey="close"
                stroke={BRAND.blue}
                strokeWidth={2}
                dot={(props: any) => {
                  if (props?.payload?.interpolated) return <g key={`i-${props.index}`} />;
                  return <circle key={`c-${props.index}`} cx={props.cx} cy={props.cy} r={3.5} fill={BRAND.yellow} stroke={BRAND.blue} strokeWidth={1} />;
                }}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
      <div className={`${UI.card} p-3`}>
        <div className={`text-xs ${UI.title} mb-1`}>Implied carry by contract</div>
        <Def title={unit === 'basis' ? 'Price basis' : 'Implied carry'} formula={unit === 'basis' ? '(F_ref−F)/F_ref' : 'ln(F_ref/F)/ΔT'} extra={curve.carry_mode === 'consecutive' ? 'consecutive 相邻对' : 'vs selected anchor'} />
        <div className="h-[320px] mt-2">
          <ResponsiveContainer>
            <BarChart data={curveChart} margin={{ top: 8, right: 16, left: 12, bottom: denseTicks ? 28 : 40 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
              <XAxis
                dataKey="contract"
                interval={0}
                tick={(props) => <RankDateTick {...props} rows={barTicks} dense={denseTicks} />}
                height={denseTicks ? 64 : 48}
                label={{ value: 'Listed contract · F-rank / expiry', position: 'insideBottom', offset: denseTicks ? -18 : -22, fontSize: 11, fill: BRAND.ink }}
              />
              <YAxis
                domain={carryDomain}
                tick={AXIS_TICK}
                tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`}
                label={{ value: unit === 'basis' ? 'Price basis' : 'Implied carry', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }}
              />
              <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => pct(Number(v))} />
              <ReferenceLine y={0} stroke={BRAND.ink} />
              <Bar dataKey={unit === 'basis' ? 'basis' : 'implied'}>
                {curveChart.map((r, i) => (
                  <Cell key={i} fill={(Number(unit === 'basis' ? r.basis : r.implied) || 0) < 0 ? BRAND.citicRed : BRAND.blue} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
      <div className={`${UI.card} p-3`}>
        <div className={`text-xs ${UI.title} mb-1`}>Constant-maturity curve</div>
        <Def title="常期限插值" formula="在已有到期之间对 close 线性插值" extra="coverage 不足时留空，不外推" />
        <div className="h-[280px] mt-2">
          <ResponsiveContainer>
            <LineChart data={cmChart} margin={{ top: 8, right: 16, left: 8, bottom: 24 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
              <XAxis dataKey="tenor" tick={AXIS_TICK} label={{ value: 'Tenor', position: 'insideBottom', offset: -12, fontSize: 11, fill: BRAND.ink }} />
              <YAxis domain={cmDomain} tick={AXIS_TICK} tickFormatter={(v) => px(Number(v), 0)} label={{ value: 'Interpolated close', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
              <Tooltip contentStyle={CHART_TOOLTIP} />
              <Line dataKey="price" stroke={seriesColor(0)} strokeWidth={2} connectNulls={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
      <div className={`${UI.card} p-3 overflow-x-auto`}>
        <div className="flex items-center justify-between mb-2">
          <div className={`text-xs ${UI.title}`}>合约表</div>
          <button
            type="button"
            className={`text-[10px] ${UI.title} flex items-center gap-1`}
            onClick={() => downloadCsv(`${curve.asset}_${curve.as_of_date}_curve.csv`, (curve.contracts || []) as any)}
          >
            <Download size={12} /> CSV
          </button>
        </div>
        <table className="w-full text-[11px]">
          <thead>
            <tr className="text-left text-slate-500">
              <th className="py-1">Rank</th>
              <th>Contract</th>
              <th>Expiry (est.)</th>
              <th>DTE</th>
              <th>Close</th>
              <th>Δ</th>
              <th>Ref</th>
              <th>IC</th>
              <th>Basis</th>
              <th>Flags</th>
            </tr>
          </thead>
          <tbody>
            {(curve.contracts || []).map((p) => (
              <tr key={p.contract} className="border-t border-slate-100">
                <td className={`py-1 ${UI.title}`}>{p.rank_label}</td>
                <td className="font-mono">{p.contract}</td>
                <td>{p.expiry}{p.expiry_estimated ? ' est.' : ''}</td>
                <td>{p.dte}</td>
                <td>{px(p.close)}</td>
                <td className={(p.daily_change ?? 0) < 0 ? UI.neg : UI.pos}>{num(p.daily_change)}</td>
                <td className="font-mono">{p.ref_contract || '—'}</td>
                <td>{pct(p.implied_carry)}</td>
                <td>{pct(p.price_basis)}</td>
                <td className="text-slate-500">{(p.flags || []).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

const RollPage: React.FC<{
  roll: CarryRollYieldResponse | null;
  rollDte: number;
  setRollDte: (n: number) => void;
  unit: 'ann' | 'basis';
}> = ({ roll, rollDte, setRollDte, unit }) => {
  const rel = (roll?.fixed_pair_relative_return?.series || []).map((r) => {
    const v = r.fixed_pair_relative_return;
    // Incomplete windows stop before the 1M horizon, often because the near contract expires.
    // Annualising those short holds flattens the axis, so the chart keeps completed windows only.
    return { d: r.d, relative: typeof v === 'number' && !r.incomplete_forward ? v : null };
  });
  const hold = (roll?.holding?.series || []).map((r) => ({ d: r.d, pnl: r.pnl }));
  const segs = (roll?.segments || []).map((s) => ({
    pair: `${s.near_rank}→${s.far_rank}`,
    long: s.theoretical_long_roll_yield,
    date: `${s.near_expiry || ''} / ${s.far_expiry || ''}`,
  }));
  const segTicks = segs.map((s) => ({ key: s.pair, rank: s.pair, date: s.date }));
  const denseSegs = segs.length > 6;
  return (
    <div className="space-y-3">
      <div className={`${UI.card} p-3 flex flex-wrap gap-2 items-end`}>
        <label className="text-[10px] font-bold text-slate-500">
          展期阈值 DTE
          <input type="number" min={0} max={60} className={`${selectClass} block mt-0.5 w-20`} value={rollDte} onChange={(e) => setRollDte(Number(e.target.value))} />
        </label>
      </div>
      {!roll ? <div className="text-xs text-slate-400">等待计算结果</div> : null}
      {roll && roll.status && roll.status !== 'ok' ? <Unavailable title="Roll Yield" reason={roll.reason || roll.status} /> : null}
      {roll && (!roll.status || roll.status === 'ok') && (
        <>
          <Def title="Theoretical long roll yield" formula="≈ ln(F_near/F_far)/ΔT" extra={roll.theoretical_note} />
          <div className={`${UI.card} p-3 h-[320px]`}>
            <div className={`text-xs ${UI.title} mb-1`}>相邻合约理论多头展期收益</div>
            <ResponsiveContainer>
              <BarChart data={segs} margin={{ top: 8, right: 16, left: 12, bottom: denseSegs ? 28 : 36 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                <XAxis
                  dataKey="pair"
                  interval={0}
                  tick={(props) => <RankDateTick {...props} rows={segTicks} dense={denseSegs} />}
                  height={denseSegs ? 64 : 48}
                  label={{ value: 'Adjacent pair · F-rank / expiry', position: 'insideBottom', offset: denseSegs ? -16 : -20, fontSize: 11, fill: BRAND.ink }}
                />
                <YAxis
                  domain={paddedDomain(segs.map((s) => s.long), 0.12, true)}
                  tick={AXIS_TICK}
                  tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`}
                  label={{ value: 'Long roll yield', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }}
                />
                <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => pct(Number(v))} />
                <ReferenceLine y={0} stroke={BRAND.ink} />
                <Bar dataKey="long" fill={BRAND.blue} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <Def title="Fixed-pair relative return" formula="ln(F_near,exit/F_near,entry) − ln(F_far,exit/F_far,entry)" extra={roll.fixed_pair_relative_return_note} />
          <div className={`${UI.card} p-3`}>
            <div className={`text-xs ${UI.title} mb-1`}>Fixed-pair relative return · 1M · {unit === 'basis' ? 'unannualised' : 'annualised'}</div>
            <p className={UI.subtitle}>未走完 1M 持有窗口的点留空。近月提前到期时，短窗口年化会把坐标轴拉平。</p>
            <ChartZoomFrame data={rel as any} yKeys={['relative']} dateKey="d" height={280}>
              {(win) => (
                <ResponsiveContainer>
                  <LineChart data={win.data} margin={{ top: 8, right: 16, left: 8, bottom: 16 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                    <XAxis dataKey="d" tick={AXIS_TICK} label={{ value: 'Date', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                    <YAxis domain={win.yDomain || rowDomain(win.data as any, ['relative'], true)} tick={AXIS_TICK} tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`} label={{ value: 'Relative return', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                    <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => pct(Number(v))} />
                    <Line dataKey="relative" stroke={seriesColor(1)} dot={false} connectNulls={false} />
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartZoomFrame>
          </div>
          <div className={`${UI.card} p-3 space-y-2`}>
            <div className={`text-xs ${UI.title}`}>单品种按规则展期的合约级 P&amp;L 草图</div>
            <p className="text-[10px] text-slate-500">{roll.holding?.note}</p>
            {roll.holding?.status !== 'ok' ? (
              <Unavailable title="Holding sketch" reason={roll.holding?.reason || 'unavailable'} />
            ) : (
              <>
                <div className="flex flex-wrap gap-2">
                  <Kpi label="Total P&L" value={num(roll.holding?.total_pnl, 0)} hint={`乘数 ${roll.holding?.multiplier} · ${roll.holding?.multiplier_source}`} />
                  <Kpi label="Rolls" value={String(roll.holding?.rolls ?? '—')} />
                  <Kpi label="Max DD" value={num(roll.holding?.max_drawdown, 0)} tone="neg" />
                  <Kpi label="Sharpe (sketch)" value={num(roll.holding?.sharpe)} hint="成本为 0，不是完整回测" />
                </div>
                <ChartZoomFrame data={hold as any} yKeys={['pnl']} dateKey="d" height={260}>
                  {(win) => (
                    <ResponsiveContainer>
                      <LineChart data={win.data}>
                        <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                        <XAxis dataKey="d" tick={AXIS_TICK} label={{ value: 'Date', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                        <YAxis domain={win.yDomain || rowDomain(win.data as any, ['pnl'])} tick={AXIS_TICK} label={{ value: 'P&L', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                        <Tooltip contentStyle={CHART_TOOLTIP} />
                        <Line dataKey="pnl" stroke={BRAND.blue} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  )}
                </ChartZoomFrame>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
};

const PairSelect: React.FC<{
  contracts: { contract: string; rank_label: string; expiry?: string }[];
  near: string;
  far: string;
  setNear: (v: string) => void;
  setFar: (v: string) => void;
}> = ({ contracts, near, far, setNear, setFar }) => (
  <>
    <label className="text-[10px] font-bold text-slate-500">
      Near
      <select className={`${selectClass} block mt-0.5`} value={near} onChange={(e) => setNear(e.target.value)}>
        {contracts.map((c) => <option key={c.contract} value={c.contract}>{c.rank_label} · {c.expiry || ''} · {c.contract}</option>)}
      </select>
    </label>
    <label className="text-[10px] font-bold text-slate-500">
      Far
      <select className={`${selectClass} block mt-0.5`} value={far} onChange={(e) => setFar(e.target.value)}>
        {contracts.map((c) => <option key={c.contract} value={c.contract}>{c.rank_label} · {c.expiry || ''} · {c.contract}</option>)}
      </select>
    </label>
  </>
);

const SpreadPage: React.FC<{
  contracts: { contract: string; rank_label: string }[];
  near: string;
  far: string;
  setNear: (v: string) => void;
  setFar: (v: string) => void;
  direction: 'long_near_short_far' | 'short_near_long_far';
  setDirection: (v: 'long_near_short_far' | 'short_near_long_far') => void;
  qtyNear: number;
  qtyFar: number;
  setQtyNear: (n: number) => void;
  setQtyFar: (n: number) => void;
  holdDays: number;
  setHoldDays: (n: number) => void;
  spread: CarryCalendarSpreadResponse | null;
}> = ({
  contracts, near, far, setNear, setFar, direction, setDirection,
  qtyNear, qtyFar, setQtyNear, setQtyFar, holdDays, setHoldDays, spread,
}) => {
  const hist = spread?.history || [];
  return (
    <div className="space-y-3">
      <div className={`${UI.card} p-3 flex flex-wrap gap-2 items-end`}>
        <PairSelect contracts={contracts} near={near} far={far} setNear={setNear} setFar={setFar} />
        <label className="text-[10px] font-bold text-slate-500">
          方向
          <select className={`${selectClass} block mt-0.5`} value={direction} onChange={(e) => setDirection(e.target.value as any)}>
            <option value="long_near_short_far">多近空远</option>
            <option value="short_near_long_far">空近多远</option>
          </select>
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          近月数量
          <input type="number" className={`${selectClass} block mt-0.5 w-16`} value={qtyNear} onChange={(e) => setQtyNear(Number(e.target.value))} />
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          远月数量
          <input type="number" className={`${selectClass} block mt-0.5 w-16`} value={qtyFar} onChange={(e) => setQtyFar(Number(e.target.value))} />
        </label>
        <label className="text-[10px] font-bold text-slate-500">
          持有交易日
          <input type="number" min={1} max={252} className={`${selectClass} block mt-0.5 w-16`} value={holdDays} onChange={(e) => setHoldDays(Number(e.target.value))} />
        </label>
      </div>
      {spread && spread.status && spread.status !== 'ok' ? <Unavailable title="Calendar Spreads" reason={spread.reason || spread.status} /> : null}
      {spread && (!spread.status || spread.status === 'ok') && (
        <>
          <div className="flex flex-wrap gap-2">
            <Kpi label="Spread F_near − F_far" value={num(spread.current?.spread)} hint={`${spread.near_contract} − ${spread.far_contract}`} />
            <Kpi label="Log spread" value={num(spread.current?.log_spread, 4)} hint="ln(F_near / F_far)" />
            <Kpi label="Z-score" value={num(spread.stats?.zscore)} hint={spread.stats?.insufficient ? '样本不足' : `n=${spread.stats?.n ?? '—'}`} />
            <Kpi label="分位" value={spread.stats?.percentile == null ? '—' : `${(spread.stats.percentile * 100).toFixed(0)}%`} />
            <Kpi label={`${spread.holding_horizon_days}D holding P&L`} value={num(spread.latest_holding_pnl, 0)} hint={`乘数 ${spread.multiplier ?? '—'} · ${spread.multiplier_source} · 样本 ${spread.holding_samples ?? 0}`} />
          </div>
          <Def title="P&L" formula={spread.pnl_formula || 'sign * (q_near * M * dF_near − q_far * M * dF_far)'} extra="多近空远与空近多远符号相反。策略信号回测留到后续阶段。" />
          <div className={`${UI.card} p-3`}>
            <div className={`text-xs ${UI.title} mb-1`}>Calendar spread history</div>
            <ChartZoomFrame data={hist as any} yKeys={['spread', 'log_spread']} dateKey="d" height={300}>
              {(win) => (
                <ResponsiveContainer>
                  <LineChart data={win.data}>
                    <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                    <XAxis dataKey="d" tick={AXIS_TICK} label={{ value: 'Date', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                    <YAxis yAxisId="l" domain={win.yDomain || rowDomain(win.data as any, ['spread'])} tick={AXIS_TICK} label={{ value: 'F_near − F_far', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                    <YAxis yAxisId="r" orientation="right" domain={rowDomain(win.data as any, ['log_spread'])} tick={AXIS_TICK} label={{ value: 'ln(F_near/F_far)', angle: 90, position: 'insideRight', fontSize: 11, fill: BRAND.ink }} />
                    <Tooltip contentStyle={CHART_TOOLTIP} />
                    <Legend wrapperStyle={{ fontSize: 10 }} />
                    <Line yAxisId="l" dataKey="spread" name="F_near − F_far" stroke={seriesColor(0)} dot={false} />
                    <Line yAxisId="r" dataKey="log_spread" name="ln(F_near/F_far)" stroke={seriesColor(1)} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartZoomFrame>
          </div>
        </>
      )}
    </div>
  );
};

const MomentumPage: React.FC<{
  contracts: { contract: string; rank_label: string }[];
  near: string;
  far: string;
  setNear: (v: string) => void;
  setFar: (v: string) => void;
  lookback: number;
  setLookback: (n: number) => void;
  momentum: CarryMomentumResponse | null;
  unit: 'ann' | 'basis';
}> = ({ contracts, near, far, setNear, setFar, lookback, setLookback, momentum, unit }) => {
  const pair = momentum?.fixed_pair_series || [];
  const cm = momentum?.constant_maturity_series || [];
  const scatter = (momentum?.quadrant_history || []).map((r) => ({
    x: r.implied_carry,
    y: r.momentum,
    regime: r.regime,
  }));
  return (
    <div className="space-y-3">
      <div className={`${UI.card} p-3 flex flex-wrap gap-2 items-end`}>
        <PairSelect contracts={contracts} near={near} far={far} setNear={setNear} setFar={setFar} />
        <label className="text-[10px] font-bold text-slate-500">
          回看
          <select className={`${selectClass} block mt-0.5`} value={lookback} onChange={(e) => setLookback(Number(e.target.value))}>
            {LOOKBACKS.map((n) => <option key={n} value={n}>{n}D</option>)}
          </select>
        </label>
      </div>
      {momentum && momentum.status && momentum.status !== 'ok' ? <Unavailable title="Carry Momentum" reason={momentum.reason || momentum.status} /> : null}
      {momentum && (!momentum.status || momentum.status === 'ok') && (
        <>
          <div className="flex flex-wrap gap-2">
            <Kpi label="当前 IC" value={pct(momentum.current?.implied_carry)} hint={`${momentum.near_contract} / ${momentum.far_contract} · ${unit}`} />
            <Kpi label={`固定对动量 ${momentum.lookback}D`} value={pct(momentum.current?.momentum)} tone={(momentum.current?.momentum ?? 0) < 0 ? 'neg' : 'plain'} />
            <Kpi label="象限" value={momentum.quadrant?.regime || '—'} hint="相对窗口内 IC 均值：high/low × improving/deteriorating" />
          </div>
          <Def title="Fixed-pair momentum" formula="IC_pair(t) − IC_pair(t−L)" extra={momentum.definitions?.fixed_pair_momentum} />
          <div className={`${UI.card} p-3`}>
            <div className={`text-xs ${UI.title} mb-1`}>Fixed-pair carry and momentum</div>
            <ChartZoomFrame data={pair as any} yKeys={['implied_carry', 'momentum']} dateKey="d" height={300}>
              {(win) => (
                <ResponsiveContainer>
                  <LineChart data={win.data}>
                    <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                    <XAxis dataKey="d" tick={AXIS_TICK} label={{ value: 'Date', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                    <YAxis domain={win.yDomain || rowDomain(win.data as any, ['implied_carry', 'momentum'], true)} tick={AXIS_TICK} tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`} label={{ value: 'IC / momentum', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                    <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => pct(Number(v))} />
                    <Legend wrapperStyle={{ fontSize: 10 }} />
                    <Line dataKey="implied_carry" name="IC" stroke={seriesColor(0)} dot={false} connectNulls={false} />
                    <Line dataKey="momentum" name="Momentum" stroke={seriesColor(1)} dot={false} connectNulls={false} />
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartZoomFrame>
          </div>
          <Def title="Constant-maturity momentum" formula="IC_1M3M(t) − IC_1M3M(t−L)" extra="插值 1M vs 3M，不是动态 F2" />
          <div className={`${UI.card} p-3`}>
            <div className={`text-xs ${UI.title} mb-1`}>Constant-maturity 1M vs 3M</div>
            <ChartZoomFrame data={cm as any} yKeys={['implied_carry', 'momentum']} dateKey="d" height={280}>
              {(win) => (
                <ResponsiveContainer>
                  <LineChart data={win.data}>
                    <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                    <XAxis dataKey="d" tick={AXIS_TICK} label={{ value: 'Date', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                    <YAxis domain={win.yDomain || rowDomain(win.data as any, ['implied_carry', 'momentum'], true)} tick={AXIS_TICK} tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`} label={{ value: 'CM IC / momentum', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                    <Tooltip contentStyle={CHART_TOOLTIP} formatter={(v: any) => pct(Number(v))} />
                    <Legend wrapperStyle={{ fontSize: 10 }} />
                    <Line dataKey="implied_carry" name="CM IC" stroke={seriesColor(2)} dot={false} connectNulls={false} />
                    <Line dataKey="momentum" name="CM momentum" stroke={seriesColor(3)} dot={false} connectNulls={false} />
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartZoomFrame>
          </div>
          <div className={`${UI.card} p-3 h-[320px]`}>
            <div className={`text-xs ${UI.title} mb-1`}>Carry level vs momentum</div>
            <ResponsiveContainer>
              <ScatterChart margin={{ top: 8, right: 16, left: 8, bottom: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID} />
                <XAxis type="number" dataKey="x" name="IC" domain={paddedDomain(scatter.map((r) => r.x), 0.12, true)} tick={AXIS_TICK} tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`} label={{ value: 'Implied carry', position: 'insideBottom', offset: -8, fontSize: 11, fill: BRAND.ink }} />
                <YAxis type="number" dataKey="y" name="Momentum" domain={paddedDomain(scatter.map((r) => r.y), 0.12, true)} tick={AXIS_TICK} tickFormatter={(v) => `${(Number(v) * 100).toFixed(1)}%`} label={{ value: 'Momentum', angle: -90, position: 'insideLeft', fontSize: 11, fill: BRAND.ink }} />
                <Tooltip contentStyle={CHART_TOOLTIP} />
                <ReferenceLine x={momentum.level_stats?.mean ?? 0} stroke={BRAND.ink} />
                <ReferenceLine y={0} stroke={BRAND.ink} />
                <Scatter data={scatter} fill={BRAND.blue} />
              </ScatterChart>
            </ResponsiveContainer>
          </div>
          <Unavailable title="Conditional subsequent returns" reason={momentum.conditional_returns?.reason || 'Deferred to the backtest phase.'} />
        </>
      )}
    </div>
  );
};

export default CarryView;
