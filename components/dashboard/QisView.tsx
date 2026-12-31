import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts';
import { Download, Layers, RefreshCw } from 'lucide-react';
import {
  fetchAutocallSnowballRun,
  fetchCsvc300cBenchmark,
  fetchQisBacktest,
  fetchQisStrategies,
  fetchTengboHuiyingRun,
  qisHoldingsExcelUrl,
  QisAutocallMarket,
  QisAutocallStrategyType,
  QisAutocallUniverse,
  QisBacktestResponse,
  QisCsvc300cBenchmark,
  QisHedgerMode,
  QisMetrics,
  QisSideMode,
  QisSignalMode,
  QisSpreadMode,
  QisStrategyInfo,
  QisTenorPair,
  QisTradeMarker,
  QisVolRvBookMode,
  QisVolRvShortStrikeMode,
  QisVolRvShortStructure,
  QisVolRvTilt,
  QisVolRvUniverse,
  VOL_RV_STYLE_PRESETS,
  VOL_RV_OTM4_BALANCED_LEVERAGE,
  QisHomUniverse,
  QisHomRebalance,
  QisHomKurtPreset,
  QisHomCorridorPreset,
  QisHomInventoryMode,
  QisTengboMode,
  isHomStrategyId,
  isCallSkewStrategyId,
  isVolRvStyleStrategyId,
  CALL_SKEW_TARGET_OTM_DELTA,
  CALL_SKEW_OTM_DELTAS,
  isRegime2SignalMode,
  isRegimeSignalMode,
} from '../../services/api_v1';
import ChartZoomFrame from './ChartZoomFrame';
import HomQisPanel from './HomQisPanel';
import AutocallableSnowballPanel from './AutocallableSnowballPanel';
import AutocallableSnowballInspector from './AutocallableSnowballInspector';
import TengboHuiyingPanel from './TengboHuiyingPanel';
import QisLedgerPanel from './QisLedgerPanel';
import QisBasketBuilder, { BasketBuildState } from './QisBasketBuilder';
import QisVolRvIvChart from './QisVolRvIvChart';
import QisCallSkewIvChart from './QisCallSkewIvChart';
import QisCallSkewOpenStats from './QisCallSkewOpenStats';
import QisVolRvPremiumChart from './QisVolRvPremiumChart';
import { QIS } from './qisTheme';
import { seriesColor, seriesDash } from '../../utils/brand';
import { useSyncAgentContext } from '../../hooks/useSyncAgentContext';
const CAL_VOL_TENORS: { key: QisTenorPair; label: string }[] = [
  { key: '3M-6M', label: '3M–6M' },
  { key: '1M-3M', label: '1M–3M' },
];

const CAL_VOL_SIDES: { key: QisSideMode; label: string }[] = [
  { key: 'both', label: 'Long+Short' },
  { key: 'long_only', label: 'Only Long+Close' },
  { key: 'short_only', label: 'Only Short+Close' },
];

const CAL_VOL_SPREADS: { key: QisSpreadMode; label: string }[] = [
  { key: 'iv', label: 'IV spread' },
  { key: 'iv2', label: 'IV² spread' },
];

/** Sub-indices of Equity Calendar Vol. Quantile and GARCH-z sit on this row. */
const CAL_VOL_SUBINDICES: { id: 'quantile' | 'garch_z'; label: string }[] = [
  { id: 'quantile', label: 'Quantile' },
  { id: 'garch_z', label: 'GARCH-z' },
];

/**
 * Higher-level strategies. Regime is the former regime2 engine.
 * The next strategy at this same level is another entry here; leave its
 * rules unwired until they are specified.
 */
const CAL_VOL_STRATEGIES: { id: QisSignalMode; label: string }[] = [
  { id: 'regime2', label: 'Regime' },
];

function calVolSignalLabel(mode: string): string {
  return (
    CAL_VOL_SUBINDICES.find((s) => s.id === mode)?.label ??
    CAL_VOL_STRATEGIES.find((s) => s.id === mode)?.label ??
    mode
  );
}

function segBtnClass(active: boolean, disabled?: boolean) {
  const base = 'px-3 py-1.5 text-xs font-bold transition-colors';
  if (disabled) {
    return `${base} ${active ? 'bg-[#000066]/80 text-white' : 'bg-slate-100 text-slate-400'} cursor-wait`;
  }
  return `${base} ${
    active ? 'bg-[#000066] text-white' : 'bg-slate-50 text-slate-600 hover:bg-slate-100'
  }`;
}

const WINDOW_LABELS: { key: keyof QisBacktestResponse['metrics']; label: string }[] = [
  { key: '1y', label: '1 Year' },
  { key: '3y', label: '3 Year' },
  { key: '5y', label: '5 Year' },
  { key: 'max', label: 'Since inception' },
];

const DECOMP_COLORS = {
  vega: QIS.navy,
  theta: QIS.goldStroke,
  gamma: QIS.red,
  basis: QIS.blue,
  net_delta: QIS.ink,
  residual: QIS.slate,
};

/** Chart palette: NAV navy; long navy / short citicRed / close ink. */
const CHART = {
  nav: QIS.navy,
  spread: QIS.goldStroke,
  long: QIS.navy,
  short: QIS.red,
  close: QIS.ink,
  enterBand: QIS.navy,
  exitBand: QIS.red,
  /** Regime decision-band colors (match strategy thresholds, not fixed 10/90). */
  fadeExt: QIS.navy,
  accel: QIS.goldStroke,
  exhaust: QIS.slate,
  meanRev: QIS.red,
  shockExt: QIS.navy,
  shockCalm: QIS.goldStroke,
};

function scaleOpt(v: number | null | undefined, mul: number): number | null {
  if (v == null || Number.isNaN(v)) return null;
  return v * mul;
}

const CAL_VOL_UNIVERSES = [
  { key: '50', id: 'equity_3_6_calendar_vol_50', label: '50' },
  { key: '300', id: 'equity_3_6_calendar_vol_300', label: '300' },
  { key: '1000', id: 'equity_3_6_calendar_vol_1000', label: '1000' },
] as const;

type FamilyKey =
  | 'cross_calendar_carry'
  | 'calendar_vol'
  | 'csi300_vol_rv'
  | 'csi300_vol_rv_otm4'
  | 'qis_call_skew'
  | 'qis_long_skew'
  | 'qis_short_kurtosis'
  | 'qis_kurt_corr_var_rv'
  | 'qis_kurt_term_structure'
  | 'qis_basket'
  | 'autocallable_snowball'
  | 'tengbo_huiying';

const AUTOCALL_UNIVERSES_CN: { key: QisAutocallUniverse; label: string }[] = [
  { key: 'CN-300', label: 'CSI 300 + IF' },
  { key: 'CN-500', label: 'CSI 500 + IC (synth)' },
];
const AUTOCALL_UNIVERSES_US: { key: QisAutocallUniverse; label: string }[] = [
  { key: 'US-ES', label: 'SPX / ES' },
  { key: 'US-NQ', label: 'NDX / NQ (synth)' },
];

const HOM_FAMILIES: FamilyKey[] = [
  'qis_long_skew',
  'qis_short_kurtosis',
  'qis_kurt_corr_var_rv',
  'qis_kurt_term_structure',
];

const HOM_STRATEGY_OPTS: { key: FamilyKey; label: string }[] = [
  { key: 'qis_long_skew', label: 'Long Skew' },
  { key: 'qis_short_kurtosis', label: 'Short Kurtosis' },
  { key: 'qis_kurt_corr_var_rv', label: 'Kurtosis–Corridor Var RV' },
  { key: 'qis_kurt_term_structure', label: 'Kurtosis Term Structure' },
];

const HIGHER_ORDER_RISK = 'higher_order_risk';

const HOM_UNIVERSES: { key: QisHomUniverse; label: string }[] = [
  { key: '300', label: 'CSI 300' },
  { key: '50', label: 'SSE 50' },
  { key: '1000', label: 'CSI 1000' },
  { key: 'AU', label: 'SHFE Gold' },
  { key: 'SC', label: 'INE Crude' },
];

const HOM_REBALANCES: { key: QisHomRebalance; label: string }[] = [
  { key: 'daily', label: 'Daily' },
  { key: 'weekly', label: 'Weekly' },
  { key: 'biweekly', label: 'Bi-Weekly' },
  { key: 'monthly', label: 'Monthly' },
];

const HOM_KURT_PRESETS: { key: QisHomKurtPreset; label: string }[] = [
  { key: 'S1', label: 'S1 Standard' },
  { key: 'S2', label: 'S2 Carry' },
  { key: 'S3', label: 'S3 Conservative' },
];

const HOM_CORRIDOR_PRESETS: { key: QisHomCorridorPreset; label: string }[] = [
  { key: 'sym', label: '97.5–102.5%' },
  { key: 'down', label: '95–100%' },
];

const HOM_TS_PRESETS: { key: '2M' | '3M'; label: string }[] = [
  { key: '2M', label: '1M vs 2M' },
  { key: '3M', label: '1M vs 3M' },
];

const HOM_INVENTORY: { key: QisHomInventoryMode; label: string }[] = [
  { key: 'overlapping', label: 'Daily Overlap' },
  { key: 'periodic', label: 'Periodic Replace' },
  { key: 'ladder', label: 'Ladder (TS)' },
];

const BASKET_COLORS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((i) => seriesColor(i));

const VOL_RV_TILTS: { key: QisVolRvTilt; label: string }[] = [
  { key: 'balanced', label: 'Balanced' },
  { key: 'carry', label: 'Carry' },
  { key: 'defensive', label: 'Defensive' },
];

const VOL_RV_BOOK_MODES: { key: QisVolRvBookMode; label: string; hint: string }[] = [
  { key: 'both', label: 'Both', hint: '近端卖 + 远端买' },
  { key: 'short_only', label: 'Near short', hint: '只做近端卖权 + Δ hedge' },
  { key: 'long_only', label: 'Far long', hint: '只做远端买权 + Δ hedge' },
];

const VOL_RV_SHORT_STRUCTURES: { key: QisVolRvShortStructure; label: string; hint: string }[] = [
  { key: 'strangle', label: 'Strangle', hint: '近端 ATM 认购+认沽' },
  { key: 'call', label: 'Call only', hint: '近端只卖 ATM call' },
  { key: 'put', label: 'Put only', hint: '近端只卖 ATM put' },
];

const VOL_RV_SHORT_STRIKE_MODES: {
  key: QisVolRvShortStrikeMode;
  label: string;
  hint: string;
}[] = [
  { key: 'atm', label: 'ATM', hint: 'V1：近端卖 ATM（strangle / call / put）' },
  {
    key: 'otm4',
    label: 'OTM4',
    hint: 'V2：近端卖四档 OTM call（δ=0.20/0.25/0.30/0.35，手数各 N/4）',
  },
];

const VOL_RV_UNIVERSES: { key: QisVolRvUniverse; label: string }[] = [
  { key: '300', label: 'CSI 300' },
  { key: '50', label: 'SSE 50' },
  { key: '1000', label: 'CSI 1000' },
  { key: 'AU', label: 'Gold AU' },
  { key: 'SC', label: 'Crude SC' },
  { key: 'GC', label: 'COMEX GC' },
  { key: 'CL', label: 'NYMEX CL' },
  { key: 'ES', label: 'E-mini ES' },
  { key: 'NQ', label: 'E-mini NQ' },
  { key: 'CU', label: 'Copper CU' },
  { key: 'M', label: 'Meal M' },
  { key: 'I', label: 'Iron I' },
  { key: 'RB', label: 'Rebar RB' },
  { key: 'HC', label: 'Coil HC' },
  { key: 'J', label: 'Coke J' },
  { key: 'JM', label: 'Coking JM' },
  { key: 'LCO', label: 'Brent LCO' },
  { key: 'TU', label: 'US 2y TU' },
  { key: 'FV', label: 'US 5y FV' },
  { key: 'TY', label: 'US 10y TY' },
];

const VOL_RV_CHART = {
  step3: QIS.navy,
  step2: QIS.goldStroke,
  step1: QIS.blue,
  short: QIS.red,
  long: QIS.navy,
  fut: QIS.goldStroke,
  cost: QIS.slate,
  costVolBump: QIS.red,
  costFix: QIS.navy,
  costPct: QIS.goldStroke,
  costFut: QIS.blue,
  net: QIS.navy,
};

/** Overlay presets for multi-strategy NAV compare (same universe / fees as primary). */
type VolRvCompareId =
  | 'balanced_both'
  | 'balanced_otm4'
  | 'carry_short_strangle'
  | 'carry_short_call'
  | 'carry_short_call_otm4'
  | 'carry_short_put'
  | 'defensive_long'
  | 'csvc300c';

const CALL_SKEW_COMPARE_PRESETS: {
  id: 'otm20' | 'otm30' | 'fixed' | 'hedge' | 'legacy' | 'ivfilter';
  kind: 'delta' | 'mode' | 'filter';
  delta?: number;
  hedge?: boolean;
  filter?: boolean;
  label: string;
  hint: string;
  color: string;
}[] = [
  {
    id: 'otm20',
    kind: 'delta',
    delta: 0.2,
    label: '20Δ',
    hint: 'Call Skew 卖出近月 20Δ call',
    color: QIS.navy,
  },
  {
    id: 'otm30',
    kind: 'delta',
    delta: 0.3,
    label: '30Δ',
    hint: 'Call Skew 卖出近月 30Δ call',
    color: QIS.red,
  },
  {
    id: 'fixed',
    kind: 'mode',
    hedge: false,
    label: '固定',
    hint: '每日固定开仓，开仓日 vega 中性',
    color: QIS.goldStroke,
  },
  {
    id: 'hedge',
    kind: 'mode',
    hedge: true,
    label: '对冲开仓',
    hint: '在固定开仓上，按 ATM−OTM IV 分位调整手数，对冲台账剩余 vega',
    color: QIS.blue,
  },
  {
    id: 'legacy',
    kind: 'filter',
    filter: false,
    label: '无过滤',
    hint: '固定开仓、不做 ATM−OTM 过滤的老版本',
    color: QIS.ink,
  },
  {
    id: 'ivfilter',
    kind: 'filter',
    filter: true,
    label: 'IV过滤',
    hint: '固定开仓，ATM−OTM 大于等于当前阈值时当天不开新仓',
    color: QIS.gold,
  },
];

type CallSkewCompareId = (typeof CALL_SKEW_COMPARE_PRESETS)[number]['id'];

function callSkewCompareIsPrimary(
  preset: (typeof CALL_SKEW_COMPARE_PRESETS)[number],
  delta: number,
  hedge: boolean,
  filterOn: boolean,
): boolean {
  if (preset.kind === 'delta') return Math.abs((preset.delta ?? 0) - delta) < 1e-9;
  if (preset.kind === 'filter') return Boolean(preset.filter) === filterOn && !hedge;
  return Boolean(preset.hedge) === hedge;
}

function callSkewCompareFetch(
  preset: (typeof CALL_SKEW_COMPARE_PRESETS)[number],
  delta: number,
  hedge: boolean,
  filterOn: boolean,
  spreadMax: number,
): { delta: number; hedge: boolean; filter: boolean; spreadMax: number } {
  if (preset.kind === 'delta') {
    return { delta: preset.delta ?? delta, hedge, filter: filterOn && !hedge, spreadMax };
  }
  if (preset.kind === 'filter') {
    return { delta, hedge: false, filter: Boolean(preset.filter), spreadMax };
  }
  const nextHedge = Boolean(preset.hedge);
  return { delta, hedge: nextHedge, filter: filterOn && !nextHedge, spreadMax };
}

function callSkewDeltaLabel(delta: number): string {
  return `${Math.round(delta * 100)}Δ`;
}

const VOL_RV_COMPARE_PRESETS: {
  id: VolRvCompareId;
  label: string;
  hint: string;
  tilt: QisVolRvTilt;
  book_mode: QisVolRvBookMode;
  short_structure: QisVolRvShortStructure;
  short_strike_mode?: QisVolRvShortStrikeMode;
  color: string;
  dash?: string;
  kind?: 'strategy' | 'benchmark';
}[] = [
  {
    id: 'balanced_both',
    label: 'Balanced ATM',
    hint: 'Balanced · both · ATM strangle',
    tilt: 'balanced',
    book_mode: 'both',
    short_structure: 'strangle',
    short_strike_mode: 'atm',
    color: QIS.navy,
  },
  {
    id: 'balanced_otm4',
    label: 'Balanced OTM4',
    hint: 'Balanced · both · OTM4 calls (δ=0.20–0.35, N/4)',
    tilt: 'balanced',
    book_mode: 'both',
    short_structure: 'strangle',
    short_strike_mode: 'otm4',
    color: QIS.red,
  },
  {
    id: 'carry_short_strangle',
    label: 'Carry strangle',
    hint: 'Carry · near short · ATM strangle',
    tilt: 'carry',
    book_mode: 'short_only',
    short_structure: 'strangle',
    short_strike_mode: 'atm',
    color: QIS.goldStroke,
  },
  {
    id: 'carry_short_call',
    label: 'Carry call ATM',
    hint: 'Carry · near short · ATM call only',
    tilt: 'carry',
    book_mode: 'short_only',
    short_structure: 'call',
    short_strike_mode: 'atm',
    color: QIS.blue,
  },
  {
    id: 'carry_short_call_otm4',
    label: 'Carry call OTM4',
    hint: 'Carry · near short · OTM4 calls (δ=0.20–0.35, N/4)',
    tilt: 'carry',
    book_mode: 'short_only',
    short_structure: 'call',
    short_strike_mode: 'otm4',
    color: QIS.ink,
  },
  {
    id: 'carry_short_put',
    label: 'Carry put',
    hint: 'Carry · near short · put only',
    tilt: 'carry',
    book_mode: 'short_only',
    short_structure: 'put',
    short_strike_mode: 'atm',
    color: QIS.red,
    dash: '2 2',
  },
  {
    id: 'defensive_long',
    label: 'Defensive',
    hint: 'Defensive · far long · OTM strangle',
    tilt: 'defensive',
    book_mode: 'long_only',
    short_structure: 'strangle',
    short_strike_mode: 'atm',
    color: QIS.navy,
    dash: '2 2',
  },
  {
    id: 'csvc300c',
    label: 'CSVC300C',
    hint: 'Wind CSVC300C.WI · 沪深300股指期权波动率策略C型',
    tilt: 'balanced',
    book_mode: 'both',
    short_structure: 'strangle',
    short_strike_mode: 'atm',
    color: QIS.slate,
    kind: 'benchmark',
  },
];

function volRvPrimaryMatchesCompare(
  preset: (typeof VOL_RV_COMPARE_PRESETS)[number],
  tilt: QisVolRvTilt,
  book: QisVolRvBookMode,
  short: QisVolRvShortStructure,
  strike: QisVolRvShortStrikeMode,
): boolean {
  if (preset.kind === 'benchmark') return false;
  if (preset.tilt !== tilt || preset.book_mode !== book) return false;
  const presetSk = preset.short_strike_mode || 'atm';
  if (presetSk !== strike) return false;
  if (book === 'short_only' && strike === 'atm') return preset.short_structure === short;
  // OTM4 short book is always calls (engine ignores put for otm4); call≈strangle.
  if (book === 'short_only' && strike === 'otm4') {
    const primaryOtm4Calls = short !== 'put';
    const presetOtm4Calls = (preset.short_structure || 'strangle') !== 'put';
    return primaryOtm4Calls === presetOtm4Calls;
  }
  return true;
}

type MarkerKind = 'long' | 'short' | 'close';

function fmtPct(x: number | null | undefined, digits = 2) {
  if (x == null || Number.isNaN(x)) return '—';
  return `${(x * 100).toFixed(digits)}%`;
}

function fmtNum(x: number | null | undefined, digits = 2) {
  if (x == null || Number.isNaN(x)) return '—';
  return x.toFixed(digits);
}

function fmtMoney(x: number | null | undefined) {
  if (x == null || Number.isNaN(x)) return '—';
  return x.toLocaleString('en-CN', { maximumFractionDigits: 0 });
}

/** Derive Long/Short/Close markers from executed position transitions. */
function markersFromPosition(
  dates: string[],
  position: number[],
  yAt: (i: number) => number | null,
): { d: string; y: number; kind: MarkerKind }[] {
  const out: { d: string; y: number; kind: MarkerKind }[] = [];
  for (let i = 1; i < dates.length; i++) {
    const prev = position[i - 1] ?? 0;
    const curr = position[i] ?? 0;
    if (prev === curr) continue;
    const y = yAt(i);
    if (y == null || Number.isNaN(y)) continue;
    const kind: MarkerKind = curr === 1 ? 'long' : curr === -1 ? 'short' : 'close';
    out.push({ d: dates[i], y, kind });
  }
  return out;
}

function normalizeTradeMarkers(
  raw: QisTradeMarker[] | undefined,
  fallback: { d: string; y: number; kind: MarkerKind }[],
  levelScale = 100,
): { d: string; y: number; kind: MarkerKind }[] {
  if (!raw?.length) return fallback;
  const out: { d: string; y: number; kind: MarkerKind }[] = [];
  for (const m of raw) {
    const kind = (m.kind === 'long' || m.kind === 'short' || m.kind === 'close'
      ? m.kind
      : m.position === 1
        ? 'long'
        : m.position === -1
          ? 'short'
          : 'close') as MarkerKind;
    const y =
      m.sos != null && Number.isFinite(m.sos)
        ? m.sos
        : m.spread != null && Number.isFinite(m.spread)
          ? m.spread * levelScale
          : null;
    if (y == null) continue;
    out.push({ d: m.d, y, kind });
  }
  return out.length ? out : fallback;
}

function markerMap(markers: { d: string; y: number; kind: MarkerKind }[]) {
  const m = new Map<string, MarkerKind>();
  for (const x of markers) m.set(x.d, x.kind);
  return m;
}

const markerDot = (fill: string) => (props: { cx?: number; cy?: number }) => {
  const { cx, cy } = props;
  if (cx == null || cy == null) return null;
  return <circle cx={cx} cy={cy} r={3.5} fill={fill} stroke="#fff" strokeWidth={0.75} />;
};

const QisView: React.FC = () => {
  const [strategies, setStrategies] = useState<QisStrategyInfo[]>([]);
  const [family, setFamily] = useState<FamilyKey>('csi300_vol_rv_otm4');
  const [homFamily, setHomFamily] = useState<FamilyKey>('qis_long_skew');
  const [universe, setUniverse] = useState<'50' | '300' | '1000'>('300');
  const [tenorPair, setTenorPair] = useState<QisTenorPair>('3M-6M');
  const [sideMode, setSideMode] = useState<QisSideMode>('both');
  const [spreadMode, setSpreadMode] = useState<QisSpreadMode>('iv');
  const [signalMode, setSignalMode] = useState<QisSignalMode>('quantile');
  const [stopLoss, setStopLoss] = useState(false);
  const [maxDdPct, setMaxDdPct] = useState(10);
  const [reboundRatio, setReboundRatio] = useState(0.9);
  const [volUniverse, setVolUniverse] = useState<QisVolRvUniverse>('300');
  const [volTilt, setVolTilt] = useState<QisVolRvTilt>('balanced');
  const [bookMode, setBookMode] = useState<QisVolRvBookMode>(
    VOL_RV_STYLE_PRESETS.balanced.book_mode,
  );
  const [shortStructure, setShortStructure] = useState<QisVolRvShortStructure>('strangle');
  const [shortStrikeMode, setShortStrikeMode] = useState<QisVolRvShortStrikeMode>('otm4');
  const [lambdaTilt, setLambdaTilt] = useState(VOL_RV_OTM4_BALANCED_LEVERAGE.lambda_tilt);
  const [lMin, setLMin] = useState(VOL_RV_OTM4_BALANCED_LEVERAGE.l_min);
  const [lMax, setLMax] = useState(VOL_RV_OTM4_BALANCED_LEVERAGE.l_max);
  const [targetOtmDelta, setTargetOtmDelta] = useState(0.15);
  /** Call Skew short-call |delta|. Discrete 20/30; default 20. */
  const [callSkewOtmDelta, setCallSkewOtmDelta] = useState(CALL_SKEW_TARGET_OTM_DELTA);
  /** Off = fixed daily vega-neutral open. On = tilt that open to offset live-book vega. */
  const [callSkewVegaHedge, setCallSkewVegaHedge] = useState(false);
  const [callSkewIvFilter, setCallSkewIvFilter] = useState(false);
  const [callSkewIvSpreadMax, setCallSkewIvSpreadMax] = useState(0);
  const [callSkewCompareIds, setCallSkewCompareIds] = useState<CallSkewCompareId[]>([]);
  const [callSkewOverlayNav, setCallSkewOverlayNav] = useState<
    Partial<Record<CallSkewCompareId, { d: string; nav: number }[]>>
  >({});
  const [callSkewOverlayMetrics, setCallSkewOverlayMetrics] = useState<
    Partial<Record<CallSkewCompareId, QisBacktestResponse['metrics']>>
  >({});
  const [callSkewCompareStatus, setCallSkewCompareStatus] = useState('');
  const [longDeltaThr, setLongDeltaThr] = useState(0);
  const [hedgerMode, setHedgerMode] = useState<QisHedgerMode>('eod_close');
  /** Multi-select overlay NAV series for Vol RV compare chart. */
  const [volRvCompareIds, setVolRvCompareIds] = useState<VolRvCompareId[]>([]);
  const [volRvOverlayNav, setVolRvOverlayNav] = useState<
    Partial<Record<VolRvCompareId, { d: string; nav: number }[]>>
  >({});
  const [volRvCompareStatus, setVolRvCompareStatus] = useState('');
  /** Metrics table source: primary Vol RV vs Wind CSVC300C (aligned to strategy window). */
  const [metricsSource, setMetricsSource] = useState<'primary' | 'csvc300c'>('primary');
  const [csvcBench, setCsvcBench] = useState<QisCsvc300cBenchmark | null>(null);
  const [csvcMetricsStatus, setCsvcMetricsStatus] = useState('');

  const applyVolTiltPreset = (tilt: QisVolRvTilt) => {
    const preset = VOL_RV_STYLE_PRESETS[tilt];
    setVolTilt(tilt);
    setBookMode(preset.book_mode);
    setShortStructure('strangle');
    const useOtm4L = family === 'csi300_vol_rv_otm4' && tilt === 'balanced';
    setLambdaTilt(useOtm4L ? VOL_RV_OTM4_BALANCED_LEVERAGE.lambda_tilt : preset.lambda_tilt);
    setLMin(useOtm4L ? VOL_RV_OTM4_BALANCED_LEVERAGE.l_min : preset.l_min);
    setLMax(useOtm4L ? VOL_RV_OTM4_BALANCED_LEVERAGE.l_max : preset.l_max);
  };
  const [optFeePct, setOptFeePct] = useState(0);
  const [optSlipPct, setOptSlipPct] = useState(0);
  const [futFeePct, setFutFeePct] = useState(0);
  const [futSlipPct, setFutSlipPct] = useState(0);
  /** Vol-bump option TC (B76 ±bump + fix_tc). Default off → cost ≡ 0 unless % fees set. */
  const [useVolBumpTc, setUseVolBumpTc] = useState(false);
  const [fixTcPts, setFixTcPts] = useState(0);
  const [homUniverse, setHomUniverse] = useState<QisHomUniverse>('300');
  const [homRebalance, setHomRebalance] = useState<QisHomRebalance>('daily');
  const [homKurtPreset, setHomKurtPreset] = useState<QisHomKurtPreset>('S1');
  const [homCorridorPreset, setHomCorridorPreset] = useState<QisHomCorridorPreset>('sym');
  const [homTsPreset, setHomTsPreset] = useState<'2M' | '3M'>('2M');
  const [homInventory, setHomInventory] = useState<QisHomInventoryMode>('overlapping');
  const [homPutLevCap, setHomPutLevCap] = useState(15);
  const [homStressCap, setHomStressCap] = useState(5);
  const [homShockPct, setHomShockPct] = useState(0.2);
  const [homMinMny, setHomMinMny] = useState(0.85);
  const [homMaxMny, setHomMaxMny] = useState(1.15);
  const [ledgerChartDate, setLedgerChartDate] = useState<string | null>(null);
  const [basketBuild, setBasketBuild] = useState<BasketBuildState>({
    ready: true,
    methodConfirmed: true,
    method: 'vol_rp',
    targetVol: 0.1,
    cvarAlpha: 0.05,
    lookback: 63,
    rebalance: 21,
    specsJson: JSON.stringify([
      { id: 'vrv4:300:balanced', params: {} },
      { id: 'vrv4:1000:balanced', params: {} },
      { id: 'vrv:AU:balanced', params: {} },
      { id: 'vrv:SC:balanced', params: {} },
    ]),
    confirmedCount: 4,
  });
  const onBasketBuild = useCallback((state: BasketBuildState) => {
    setBasketBuild(state);
  }, []);
  const [carryOpenEveryN, setCarryOpenEveryN] = useState(1);
  const [carryNRoll, setCarryNRoll] = useState(2);
  const [carryBudgetFrac, setCarryBudgetFrac] = useState(1 / 21);
  const [carryShortMinDte, setCarryShortMinDte] = useState(5);
  const [acStrategyType, setAcStrategyType] = useState<QisAutocallStrategyType>('citic');
  const [acMarket, setAcMarket] = useState<QisAutocallMarket>('CN');
  const [acUniverse, setAcUniverse] = useState<QisAutocallUniverse>('CN-300');
  const [tbMode, setTbMode] = useState<QisTengboMode>('cohort');
  const [tbEnableOption, setTbEnableOption] = useState(true);
  const [tbEnableTp, setTbEnableTp] = useState(true);
  const [tbTakeProfitPa, setTbTakeProfitPa] = useState(0.06);
  const [tbFeePa, setTbFeePa] = useState(0.01);
  const [tbMmfRate, setTbMmfRate] = useState(0.02);
  const [acPreset, setAcPreset] = useState(1);
  const [acVolTarget, setAcVolTarget] = useState(0.35);
  const [acDeduction, setAcDeduction] = useState(0.06);
  const [acCouponBarrier, setAcCouponBarrier] = useState(0.6);
  const [acInspectDate, setAcInspectDate] = useState<string | null>(null);
  const [data, setData] = useState<QisBacktestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadStatus, setLoadStatus] = useState('Running backtest…');
  const [err, setErr] = useState<string | null>(null);
  /**
   * Fine-tune numeric drafts (OTM δ / thr / fee / slip / stop %): change freely,
   * then click Refresh. Everything else auto-reloads.
   */
  const [appliedManualKey, setAppliedManualKey] = useState<string | null>(null);

  const strategyId = useMemo(() => {
    if (family === 'cross_calendar_carry') return 'cross_calendar_carry';
    if (family === 'csi300_vol_rv') return 'csi300_vol_rv';
    if (family === 'csi300_vol_rv_otm4') return 'csi300_vol_rv_otm4';
    if (family === 'qis_call_skew') return 'qis_call_skew';
    if (family === 'qis_basket') return 'qis_basket';
    if (family === 'autocallable_snowball') {
      return acStrategyType === 'merqube_caie'
        ? 'autocall_snowball_merqube'
        : 'autocall_snowball_citic';
    }
    if (family === 'tengbo_huiying') return 'tengbo_huiying';
    if (HOM_FAMILIES.includes(family)) return family;
    return CAL_VOL_UNIVERSES.find((u) => u.key === universe)?.id ?? 'equity_3_6_calendar_vol_300';
  }, [family, universe, acStrategyType]);

  const isVolRv =
    strategyId === 'csi300_vol_rv' || strategyId === 'csi300_vol_rv_otm4';
  const isCallSkew = isCallSkewStrategyId(strategyId);
  const callSkewFilterOn = isCallSkew && callSkewIvFilter && !callSkewVegaHedge;
  const isVolRvLike = isVolRvStyleStrategyId(strategyId);
  const isVolRvOtm4 = strategyId === 'csi300_vol_rv_otm4';
  const callSkewFetchDelta = isCallSkew ? callSkewOtmDelta : targetOtmDelta;
  const effectiveShortStrike: QisVolRvShortStrikeMode = isVolRvOtm4
    ? 'otm4'
    : shortStrikeMode;

  const isHom = HOM_FAMILIES.includes(family);
  const homPreset = useMemo(() => {
    if (family === 'qis_short_kurtosis') return homKurtPreset;
    if (family === 'qis_kurt_corr_var_rv') return homCorridorPreset;
    if (family === 'qis_kurt_term_structure') return homTsPreset;
    return 'default';
  }, [family, homKurtPreset, homCorridorPreset, homTsPreset]);

  const stopApplies =
    family === 'calendar_vol' &&
    (signalMode === 'quantile' || isRegime2SignalMode(signalMode));
  const stopOn = stopApplies && stopLoss;

  /** Segment / strategy switches — auto refetch. */
  const autoLoadKey = useMemo(
    () =>
      JSON.stringify({
        strategyId,
        tenorPair,
        sideMode,
        spreadMode,
        signalMode,
        stopOn,
        volUniverse,
        volTilt,
        bookMode,
        shortStructure,
        shortStrikeMode,
        callSkewOtmDelta,
        callSkewVegaHedge,
        callSkewIvFilter,
        hedgerMode,
        basketReady: basketBuild.ready,
        basketMethod: basketBuild.method,
        basketTargetVol: basketBuild.targetVol,
        basketCvarAlpha: basketBuild.cvarAlpha,
        basketLookback: basketBuild.lookback,
        basketRebalance: basketBuild.rebalance,
        basketSpecs: basketBuild.specsJson,
        carryOpenEveryN,
        homUniverse,
        homRebalance,
        homPreset,
        homInventory,
        acStrategyType,
        acMarket,
        acUniverse,
        acPreset,
        acVolTarget,
        acDeduction,
        acCouponBarrier,
        tbMode,
        tbEnableOption,
        tbEnableTp,
      }),
    [
      strategyId,
      tenorPair,
      sideMode,
      spreadMode,
      signalMode,
      stopOn,
      volUniverse,
      volTilt,
      bookMode,
      shortStructure,
      shortStrikeMode,
      callSkewOtmDelta,
      callSkewVegaHedge,
      callSkewIvFilter,
      hedgerMode,
      basketBuild,
      carryOpenEveryN,
      homUniverse,
      homRebalance,
      homPreset,
      homInventory,
      acStrategyType,
      acMarket,
      acUniverse,
      acPreset,
      acVolTarget,
      acDeduction,
      acCouponBarrier,
      tbMode,
      tbEnableOption,
      tbEnableTp,
    ],
  );

  /** Number-box drafts — require explicit Refresh. */
  const manualParamKey = useMemo(
    () =>
      JSON.stringify({
        targetOtmDelta,
        longDeltaThr,
        lambdaTilt,
        lMin,
        lMax,
        optFeePct,
        optSlipPct,
        futFeePct,
        futSlipPct,
        useVolBumpTc,
        fixTcPts,
        maxDdPct,
        reboundRatio,
        carryNRoll,
        carryBudgetFrac,
        carryShortMinDte,
        homPutLevCap,
        homStressCap,
        homShockPct,
        homMinMny,
        homMaxMny,
        tbTakeProfitPa,
        tbFeePa,
        tbMmfRate,
        callSkewIvSpreadMax: callSkewFilterOn ? callSkewIvSpreadMax : 0,
      }),
    [
      targetOtmDelta,
      longDeltaThr,
      lambdaTilt,
      lMin,
      lMax,
      optFeePct,
      optSlipPct,
      futFeePct,
      futSlipPct,
      useVolBumpTc,
      fixTcPts,
      maxDdPct,
      reboundRatio,
      carryNRoll,
      carryBudgetFrac,
      carryShortMinDte,
      homPutLevCap,
      homStressCap,
      homShockPct,
      homMinMny,
      homMaxMny,
      tbTakeProfitPa,
      tbFeePa,
      tbMmfRate,
      callSkewFilterOn,
      callSkewIvSpreadMax,
    ],
  );

  const volRvCostParams = useMemo(
    () => ({
      option_fee_pct: optFeePct,
      option_slippage_pct: optSlipPct,
      futures_fee_pct: futFeePct,
      futures_slippage_pct: futSlipPct,
      use_vol_bump_tc: useVolBumpTc,
      fix_tc: useVolBumpTc ? fixTcPts : 0,
    }),
    [optFeePct, optSlipPct, futFeePct, futSlipPct, useVolBumpTc, fixTcPts],
  );
  const paramsDirty = appliedManualKey != null && appliedManualKey !== manualParamKey;

  const load = (refresh = false, signal?: AbortSignal) => {
    if (family === 'qis_basket' && !basketBuild.ready) {
      setLoading(false);
      setErr(null);
      setLoadStatus('请确认组合方法与全部子策略后再进行 Basket 组合（至少 2 个已确认子策略）。');
      return;
    }
    const manualAtRequest = manualParamKey;
    setLoading(true);
    setErr(null);
    // Soft reload keeps the previous chart frame; only clear on forced refresh so
    // the tab does not flash blank while waiting on a cache hit / cold start.
    if (refresh) {
      setData(null);
    }
    setLoadStatus(
      refresh
        ? '强制重算并覆盖缓存（可能需数分钟）…'
        : isCallSkew
          ? '加载 Call Skew（优先读库；未命中时首次可能需数分钟）…'
          : isVolRv
          ? isVolRvOtm4
            ? '加载 Vol RV OTM4（优先读库；未命中时首次可能需数分钟）…'
            : '加载 Vol RV（优先读库；未命中时首次可能需数分钟）…'
          : '加载回测（优先读库；未命中缓存时首次会较慢）…',
    );
    const onLoaded = (d: QisBacktestResponse) => {
      if (signal?.aborted) return;
      setData(d);
      setAppliedManualKey(manualAtRequest);
      setErr(null);
      const c = d._cache;
      if (c?.hit) {
        setLoadStatus(
          c.source === 'memory' ? '已从进程内存复用' : '已从结果库复用（未重跑引擎）',
        );
      } else if (c?.persisted) {
        setLoadStatus('已重算并写入结果库');
      } else {
        setLoadStatus('回测完成');
      }
    };
    const retryOpts = {
      signal,
      onRetry: ({ attempt, maxAttempts, delayMs }: { attempt: number; maxAttempts: number; delayMs: number }) => {
        setLoadStatus(
          `服务冷启动/繁忙，继续等待（${attempt}/${maxAttempts}），约 ${Math.ceil(delayMs / 1000)}s 后重试…`,
        );
      },
    };
    const req =
      family === 'autocallable_snowball'
        ? fetchAutocallSnowballRun(
            {
              strategy_type: acStrategyType,
              market: acMarket,
              universe: acUniverse,
              refresh,
              preset: acPreset,
              compare_presets: true,
              vol_target: acVolTarget,
              deduction_pa: acDeduction,
              coupon_barrier: acCouponBarrier,
              n_paths_coupon: 200,
            },
            signal,
          )
        : family === 'tengbo_huiying'
        ? fetchTengboHuiyingRun(
            {
              mode: tbMode,
              variant: '300_1000',
              enable_option: tbEnableOption,
              enable_take_profit: tbEnableTp,
              take_profit_pa: tbTakeProfitPa,
              fee_pa: tbFeePa,
              mmf_rate: tbMmfRate,
              refresh,
              book_max_cohorts: 8,
              book_launch_step: 63,
            },
            retryOpts,
          )
        : fetchQisBacktest(
            strategyId,
            refresh,
            retryOpts,
            252,
            family === 'calendar_vol' ? tenorPair : '3M-6M',
            family === 'calendar_vol' ? sideMode : 'both',
            family === 'calendar_vol' ? spreadMode : 'iv',
            family === 'calendar_vol' ? signalMode : 'quantile',
            stopOn,
            maxDdPct / 100,
            reboundRatio,
            isVolRvLike
              ? {
                  universe: volUniverse,
                  tilt: volTilt,
                  book_mode: bookMode,
                  short_structure: shortStructure,
                  short_strike_mode: effectiveShortStrike,
                  target_otm_delta: callSkewFetchDelta,
                  vega_hedge_open: isCallSkew ? callSkewVegaHedge : undefined,
                  iv_spread_filter_enabled: callSkewFilterOn ? true : undefined,
                  iv_spread_max: callSkewFilterOn ? callSkewIvSpreadMax : undefined,
                  long_delta_threshold: longDeltaThr,
                  lambda_tilt: lambdaTilt,
                  l_min: lMin,
                  l_max: lMax,
                  hedger_mode: hedgerMode,
                  ...volRvCostParams,
                  ablation: true,
                }
              : undefined,
            family === 'qis_basket'
              ? {
                  method: basketBuild.method,
                  target_vol: basketBuild.targetVol,
                  cvar_alpha: basketBuild.cvarAlpha,
                  lookback: basketBuild.lookback,
                  rebalance: basketBuild.rebalance,
                  specs: basketBuild.specsJson,
                }
              : undefined,
            family === 'cross_calendar_carry'
              ? {
                  open_every_n: carryOpenEveryN,
                  n_roll: carryNRoll,
                  daily_budget_frac: carryBudgetFrac,
                  short_min_dte: carryShortMinDte,
                }
              : undefined,
            isHom
              ? {
                  universe: homUniverse,
                  rebalance: homRebalance,
                  preset: homPreset,
                  inventory_mode: homInventory,
                  deferred_tenor: homTsPreset,
                  corridor_preset: homCorridorPreset,
                  put_lev_cap: homPutLevCap,
                  stress_cap: homStressCap,
                  shock_pct: homShockPct,
                  min_moneyness: homMinMny,
                  max_moneyness: homMaxMny,
                  option_fee_pct: optFeePct,
                  option_slippage_pct: optSlipPct,
                }
              : undefined,
          );

    req
      .then((d) => onLoaded(d))
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || signal?.aborted) return;
        const raw = (e as Error)?.message || String(e);
        // Prefer JSON {"detail":"..."} over the long URL prefix (otherwise slice hides the reason).
        let detail = '';
        const detailMatch = raw.match(/"detail"\s*:\s*"((?:\\.|[^"\\])*)"/);
        if (detailMatch) {
          try {
            detail = JSON.parse(`"${detailMatch[1]}"`);
          } catch {
            detail = detailMatch[1];
          }
        } else {
          const after = raw.indexOf(': ');
          detail = after >= 0 ? raw.slice(after + 2).trim() : raw;
          if (detail.startsWith('/api/')) detail = raw.slice(0, 80);
        }
        // 504/503：多半是冷启动或未命中缓存时引擎重跑超过 Cloud Run 时限，不是参数坏了。
        if (/\b504\b/.test(raw) || /deadline|timed out|Timeout/i.test(raw)) {
          setErr(
            '回测超时（服务端计算超过时限）。常见原因：首次未命中缓存需重跑引擎（Vol RV / Basket 多腿尤慢）。请稍后再点 Refresh；命中结果库后会快很多。',
          );
        } else if (/\b503\b|\b502\b|\b429\b/.test(raw)) {
          setErr(
            `服务冷启动或繁忙${detail ? `：${detail.slice(0, 160)}` : ''}。请稍后点 Refresh；同参数第二次通常直接读缓存。`,
          );
        } else if (/\b400\b/.test(raw)) {
          setErr(
            detail
              ? `参数无效：${detail.slice(0, 200)}`
              : '参数无效（Basket 需至少 2 个成分，或检查 lookback / 成员组合）。',
          );
        } else {
          setErr(`回测失败：${(detail || raw).slice(0, 240)}`);
        }
      })
      .finally(() => {
        if (!signal?.aborted) setLoading(false);
      });
  };

  useEffect(() => {
    const ac = new AbortController();
    fetchQisStrategies({ signal: ac.signal })
      .then((d) => {
        if (!ac.signal.aborted) setStrategies(d.strategies ?? []);
      })
      .catch(() => {
        if (!ac.signal.aborted) {
          setStrategies([
            { id: 'cross_calendar_carry', name: 'Cross Calendar Carry', family: 'futures_carry' },
            ...CAL_VOL_UNIVERSES.map((u) => ({
              id: u.id,
              name: `Equity 3-6 Calendar Vol — ${u.label}`,
              family: 'calendar_vol',
              universe: u.key,
            })),
          ]);
        }
      });
    return () => ac.abort();
  }, []);

  // Auto-load on strategy / segment changes. Fine-tune number boxes wait for Refresh.
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    const ac = new AbortController();
    loadRef.current(false, ac.signal);
    return () => ac.abort();
  }, [autoLoadKey]);

  // Vol RV Compare overlays: separate from primary load so toggling chips does not
  // abort/refetch the main curve, and each preset uses its own STYLE λ/L (cache hit).
  useEffect(() => {
    if (!isVolRv) {
      setVolRvOverlayNav({});
      setVolRvCompareStatus('');
      return;
    }
    const presets = VOL_RV_COMPARE_PRESETS.filter(
      (p) =>
        volRvCompareIds.includes(p.id) &&
        !volRvPrimaryMatchesCompare(p, volTilt, bookMode, shortStructure, effectiveShortStrike),
    );
    // Drop deselected series immediately; keep already-fetched ones while refetching.
    setVolRvOverlayNav((prev) => {
      const next: Partial<Record<VolRvCompareId, { d: string; nav: number }[]>> = {};
      for (const p of presets) {
        const hit = prev[p.id];
        if (hit) next[p.id] = hit;
      }
      return next;
    });
    if (!presets.length) {
      setVolRvCompareStatus('');
      return;
    }
    // Wait for primary load to finish — starting overlays mid-load gets aborted on
    // every autoLoadKey change and left the status stuck on「拉取中」.
    if (loading || !data?.nav?.length) {
      setVolRvCompareStatus('等待主曲线…');
      return;
    }

    const ac = new AbortController();
    setVolRvCompareStatus(`Compare 拉取中（${presets.length}）…`);

    Promise.all(
      presets.map(async (p) => {
        try {
          if (p.kind === 'benchmark' && p.id === 'csvc300c') {
            const b = await fetchCsvc300cBenchmark(
              { signal: ac.signal },
              {
                start: data?.summary?.start ?? null,
                end: data?.summary?.end ?? null,
              },
            );
            setCsvcBench(b);
            const nav = (b.dates || [])
              .map((d, i) => ({
                d: String(d).slice(0, 10),
                nav: Number(b.nav?.[i]),
              }))
              .filter((r) => r.d && Number.isFinite(r.nav));
            return { id: p.id, nav, cacheLabel: 'BENCH' } as const;
          }
          const style = VOL_RV_STYLE_PRESETS[p.tilt];
          const cmpStrike = p.short_strike_mode || 'atm';
          const cmpOtm4Balanced = cmpStrike === 'otm4' && p.tilt === 'balanced';
          const d = await fetchQisBacktest(
            cmpStrike === 'otm4' ? 'csi300_vol_rv_otm4' : 'csi300_vol_rv',
            false,
            {
              signal: ac.signal,
              onRetry: ({ attempt, maxAttempts, delayMs }) => {
                setVolRvCompareStatus(
                  `Compare ${p.label} 等待缓存/冷启动（${attempt}/${maxAttempts}，~${Math.ceil(delayMs / 1000)}s）…`,
                );
              },
            },
            252,
            '3M-6M',
            'both',
            'iv',
            'quantile',
            false,
            0.1,
            0.9,
            {
              universe: volUniverse,
              tilt: p.tilt,
              book_mode: p.book_mode,
              short_structure: p.short_structure,
              short_strike_mode: cmpStrike,
              // Canonical style knobs — match what Tilt buttons persist into cache.
              lambda_tilt: cmpOtm4Balanced
                ? VOL_RV_OTM4_BALANCED_LEVERAGE.lambda_tilt
                : style.lambda_tilt,
              l_min: cmpOtm4Balanced ? VOL_RV_OTM4_BALANCED_LEVERAGE.l_min : style.l_min,
              l_max: cmpOtm4Balanced ? VOL_RV_OTM4_BALANCED_LEVERAGE.l_max : style.l_max,
              target_otm_delta: targetOtmDelta,
              long_delta_threshold: longDeltaThr,
              hedger_mode: hedgerMode,
              ...volRvCostParams,
              ablation: true,
            },
          );
          const nav = (d.nav ?? [])
            .map((r) => ({
              d: String(r.d ?? '').slice(0, 10),
              nav: Number(r.nav),
            }))
            .filter((r) => r.d && Number.isFinite(r.nav));
          const hit = d._cache?.hit;
          const src = d._cache?.source;
          return {
            id: p.id,
            nav,
            cacheLabel: hit ? `HIT/${src ?? '?'}` : 'MISS',
          } as const;
        } catch (e) {
          if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) throw e;
          return { id: p.id, nav: null, cacheLabel: 'FAIL' } as const;
        }
      }),
    )
      .then((rows) => {
        if (ac.signal.aborted) return;
        const next: Partial<Record<VolRvCompareId, { d: string; nav: number }[]>> = {};
        let ok = 0;
        const tags: string[] = [];
        for (const row of rows) {
          tags.push(`${row.id}:${row.cacheLabel}`);
          if (row.nav?.length) {
            next[row.id] = row.nav;
            ok += 1;
          }
        }
        setVolRvOverlayNav(next);
        const fail = presets.length - ok;
        setVolRvCompareStatus(
          fail > 0
            ? `Compare ${ok}/${presets.length}（失败 ${fail}）· ${tags.join(' · ')}`
            : `Compare ${ok} 条叠加 · ${tags.join(' · ')}`,
        );
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) {
          // Cleanup abort: next effect run replaces status; do not leave「拉取中」forever.
          return;
        }
        setVolRvCompareStatus(`Compare 拉取失败：${((e as Error)?.message || String(e)).slice(0, 120)}`);
      });

    return () => ac.abort();
    // volRvOverlayNav intentionally omitted: we only seed from it synchronously above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    family,
    isVolRv,
    effectiveShortStrike,
    volRvCompareIds,
    volUniverse,
    volTilt,
    bookMode,
    shortStructure,
    shortStrikeMode,
    targetOtmDelta,
    longDeltaThr,
    hedgerMode,
    optFeePct,
    optSlipPct,
    futFeePct,
    futSlipPct,
    useVolBumpTc,
    fixTcPts,
    volRvCostParams,
    loading,
    data?.nav?.length,
    data?.summary?.start,
    data?.summary?.end,
  ]);

  // Call Skew Compare: overlay the other OTM delta (20 vs 30) without refetching the primary curve.
  useEffect(() => {
    if (!isCallSkew) {
      setCallSkewOverlayNav({});
      setCallSkewOverlayMetrics({});
      setCallSkewCompareStatus('');
      return;
    }
    const presets = CALL_SKEW_COMPARE_PRESETS.filter(
      (p) =>
        callSkewCompareIds.includes(p.id) &&
        !callSkewCompareIsPrimary(p, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn),
    );
    setCallSkewOverlayNav((prev) => {
      const next: Partial<Record<CallSkewCompareId, { d: string; nav: number }[]>> = {};
      for (const p of presets) {
        const hit = prev[p.id];
        if (hit) next[p.id] = hit;
      }
      return next;
    });
    if (!presets.length) {
      setCallSkewOverlayMetrics({});
      setCallSkewCompareStatus('');
      return;
    }
    if (loading || !data?.nav?.length) {
      setCallSkewCompareStatus('等待主曲线…');
      return;
    }

    const ac = new AbortController();
    setCallSkewCompareStatus(`Compare 拉取中（${presets.length}）…`);

    Promise.all(
      presets.map(async (p) => {
        try {
          const d = await fetchQisBacktest(
            'qis_call_skew',
            false,
            {
              signal: ac.signal,
              onRetry: ({ attempt, maxAttempts, delayMs }) => {
                setCallSkewCompareStatus(
                  `Compare ${p.label} 等待缓存/冷启动（${attempt}/${maxAttempts}，~${Math.ceil(delayMs / 1000)}s）…`,
                );
              },
            },
            252,
            '3M-6M',
            'both',
            'iv',
            'quantile',
            false,
            0.1,
            0.9,
            {
              universe: volUniverse,
              target_otm_delta: callSkewCompareFetch(
                p,
                callSkewOtmDelta,
                callSkewVegaHedge,
                callSkewFilterOn,
                callSkewIvSpreadMax,
              ).delta,
              vega_hedge_open: callSkewCompareFetch(
                p,
                callSkewOtmDelta,
                callSkewVegaHedge,
                callSkewFilterOn,
                callSkewIvSpreadMax,
              ).hedge,
              iv_spread_filter_enabled: callSkewCompareFetch(
                p,
                callSkewOtmDelta,
                callSkewVegaHedge,
                callSkewFilterOn,
                callSkewIvSpreadMax,
              ).filter
                ? true
                : undefined,
              iv_spread_max: callSkewCompareFetch(
                p,
                callSkewOtmDelta,
                callSkewVegaHedge,
                callSkewFilterOn,
                callSkewIvSpreadMax,
              ).filter
                ? callSkewIvSpreadMax
                : undefined,
              long_delta_threshold: longDeltaThr,
              hedger_mode: hedgerMode,
              ...volRvCostParams,
              ablation: true,
            },
          );
          const nav = (d.nav ?? [])
            .map((r) => ({
              d: String(r.d ?? '').slice(0, 10),
              nav: Number(r.nav),
            }))
            .filter((r) => r.d && Number.isFinite(r.nav));
          const hit = d._cache?.hit;
          const src = d._cache?.source;
          return {
            id: p.id,
            metrics: d.metrics,
            nav,
            cacheLabel: hit ? `HIT/${src ?? '?'}` : 'MISS',
          } as const;
        } catch (e) {
          if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) throw e;
          return {
            id: p.id,
            metrics: undefined,
            nav: [] as { d: string; nav: number }[],
            cacheLabel: 'FAIL',
          } as const;
        }
      }),
    )
      .then((rows) => {
        if (ac.signal.aborted) return;
        const next: Partial<Record<CallSkewCompareId, { d: string; nav: number }[]>> = {};
        const nextMetrics: Partial<Record<CallSkewCompareId, QisBacktestResponse['metrics']>> = {};
        let ok = 0;
        const tags: string[] = [];
        for (const row of rows) {
          tags.push(`${row.id}:${row.cacheLabel}`);
          if (row.nav.length) {
            next[row.id] = row.nav;
            if (row.metrics) nextMetrics[row.id] = row.metrics;
            ok += 1;
          }
        }
        setCallSkewOverlayNav(next);
        setCallSkewOverlayMetrics(nextMetrics);
        const fail = presets.length - ok;
        setCallSkewCompareStatus(
          fail > 0
            ? `Compare ${ok}/${presets.length}（失败 ${fail}）· ${tags.join(' · ')}`
            : `Compare ${ok} 条叠加 · ${tags.join(' · ')}`,
        );
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setCallSkewCompareStatus(`Compare 拉取失败：${((e as Error)?.message || String(e)).slice(0, 120)}`);
      });

    return () => ac.abort();
    // callSkewOverlayNav intentionally omitted: seeded synchronously above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    isCallSkew,
    callSkewCompareIds,
    callSkewOtmDelta,
    callSkewVegaHedge,
    callSkewFilterOn,
    callSkewIvSpreadMax,
    volUniverse,
    longDeltaThr,
    hedgerMode,
    volRvCostParams,
    loading,
    data?.nav?.length,
  ]);

  // Preload CSVC300C metrics aligned to primary Vol RV window (for 绩效指标 toggle).
  useEffect(() => {
    if (!isVolRv) {
      setCsvcBench(null);
      setCsvcMetricsStatus('');
      setMetricsSource('primary');
      return;
    }
    if (!data?.summary?.start || !data?.summary?.end) return;
    const ac = new AbortController();
    setCsvcMetricsStatus('CSVC300C 绩效加载中…');
    fetchCsvc300cBenchmark(
      { signal: ac.signal },
      { start: data.summary.start, end: data.summary.end },
    )
      .then((b) => {
        if (ac.signal.aborted) return;
        setCsvcBench(b);
        setCsvcMetricsStatus('');
      })
      .catch((e) => {
        if ((e as Error)?.name === 'AbortError' || ac.signal.aborted) return;
        setCsvcMetricsStatus(
          `CSVC300C 绩效失败：${((e as Error)?.message || String(e)).slice(0, 100)}`,
        );
      });
    return () => ac.abort();
  }, [family, data?.summary?.start, data?.summary?.end]);

  const levelScale = useMemo(() => {
    const fromSignal = data?.signal?.level_scale;
    if (typeof fromSignal === 'number' && Number.isFinite(fromSignal)) return fromSignal;
    const fromParams = data?.params?.level_scale;
    if (typeof fromParams === 'number' && Number.isFinite(fromParams)) return fromParams;
    const mode =
      (typeof data?.params?.signal_mode === 'string'
        ? data.params.signal_mode
        : signalMode) as QisSignalMode;
    return mode === 'garch_z' ? 1 : 100;
  }, [data, signalMode]);

  const decompChart = useMemo(() => {
    const d = data?.pnl_decomposition;
    if (!d?.dates?.length) return [];
    return d.dates.map((dt, i) => ({
      d: dt,
      vega: d.vega_pnl[i],
      theta: d.theta_pnl[i],
      gamma: d.gamma_pnl[i],
      basis: d.basis_pnl[i],
      net_delta: d.net_delta_pnl[i],
      residual: d.residual_pnl[i],
    }));
  }, [data]);

  const dailyGreeksChart = useMemo(() => {
    const d = data?.pnl_daily_greeks;
    if (!d?.dates?.length) return [];
    return d.dates.map((dt, i) => ({
      d: dt,
      vega: d.vega_pnl[i],
      theta: d.theta_pnl[i],
      gamma: d.gamma_pnl[i],
    }));
  }, [data]);

  const tradeMarkers = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length || !s.position?.length) return [] as { d: string; y: number; kind: MarkerKind }[];
    const fallback = markersFromPosition(s.dates, s.position, (i) => {
      const sp = s.spread[i];
      return sp == null || Number.isNaN(sp) ? null : sp * levelScale;
    });
    return normalizeTradeMarkers(s.trade_markers, fallback, levelScale);
  }, [data, levelScale]);

  /** Markers placed on CT-IV spread scale (vol pts) for the IV reference chart. */
  const tradeMarkersIv = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length || !s.position?.length) return [] as { d: string; y: number; kind: MarkerKind }[];
    const fallback = markersFromPosition(s.dates, s.position, (i) => {
      const sp = s.spread_iv?.[i] ?? (levelScale === 100 ? s.spread[i] : null);
      return sp == null || Number.isNaN(sp) ? null : sp * 100;
    });
    const raw = s.trade_markers;
    if (!raw?.length) return fallback;
    const out: { d: string; y: number; kind: MarkerKind }[] = [];
    for (const m of raw) {
      const kind = (m.kind === 'long' || m.kind === 'short' || m.kind === 'close'
        ? m.kind
        : m.position === 1
          ? 'long'
          : m.position === -1
            ? 'short'
            : 'close') as MarkerKind;
      const y =
        m.sos_iv != null && Number.isFinite(m.sos_iv)
          ? m.sos_iv
          : m.spread_iv != null && Number.isFinite(m.spread_iv)
            ? m.spread_iv * 100
            : null;
      if (y == null) continue;
      out.push({ d: m.d, y, kind });
    }
    return out.length ? out : fallback;
  }, [data, levelScale]);

  const byKind = useMemo(() => markerMap(tradeMarkers), [tradeMarkers]);
  const byKindIv = useMemo(() => markerMap(tradeMarkersIv), [tradeMarkersIv]);

  /** Markers on garch_z scale (regime / garch_z charts). */
  const tradeMarkersGz = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length || !s.position?.length) return [] as { d: string; y: number; kind: MarkerKind }[];
    const gz = s.garch_z;
    const fallback = markersFromPosition(s.dates, s.position, (i) => {
      if (gz?.[i] != null && Number.isFinite(gz[i] as number)) return gz[i] as number;
      // garch_z mode: decision level IS garch_z
      if (levelScale === 1) {
        const sp = s.spread[i];
        return sp == null || Number.isNaN(sp) ? null : sp;
      }
      return null;
    });
    const raw = s.trade_markers;
    if (!raw?.length) return fallback;
    const out: { d: string; y: number; kind: MarkerKind }[] = [];
    for (const m of raw) {
      const kind = (m.kind === 'long' || m.kind === 'short' || m.kind === 'close'
        ? m.kind
        : m.position === 1
          ? 'long'
          : m.position === -1
            ? 'short'
            : 'close') as MarkerKind;
      const y =
        m.garch_z != null && Number.isFinite(m.garch_z)
          ? m.garch_z
          : null;
      if (y == null) continue;
      out.push({ d: m.d, y, kind });
    }
    return out.length ? out : fallback;
  }, [data, levelScale]);

  const byKindGz = useMemo(() => markerMap(tradeMarkersGz), [tradeMarkersGz]);

  const signalChart = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length) return [];
    const hasBands = Array.isArray(s.enter_hi) && s.enter_hi.length === s.dates.length;
    const kindByD = byKind;
    return s.dates.map((dt, i) => {
      const spreadPts = (s.spread[i] ?? 0) * levelScale;
      const kind = kindByD.get(dt);
      return {
        d: dt,
        spread_pts: spreadPts,
        enter_hi: hasBands && s.enter_hi![i] != null ? (s.enter_hi![i] as number) * levelScale : null,
        enter_lo: hasBands && s.enter_lo![i] != null ? (s.enter_lo![i] as number) * levelScale : null,
        exit_hi: hasBands && s.exit_hi![i] != null ? (s.exit_hi![i] as number) * levelScale : null,
        exit_lo: hasBands && s.exit_lo![i] != null ? (s.exit_lo![i] as number) * levelScale : null,
        q50: s.q50?.[i] != null ? (s.q50[i] as number) * levelScale : null,
        position: s.position[i],
        long_pt: kind === 'long' ? spreadPts : null,
        short_pt: kind === 'short' ? spreadPts : null,
        close_pt: kind === 'close' ? spreadPts : null,
      };
    });
  }, [data, byKind, levelScale]);

  /** GARCH-z chart: garch_z uses enter_*; regime uses shk_q*; regime2 uses gz_enter_* stress gate. */
  const garchZChart = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length) return [];
    const mode =
      (typeof s.signal_mode === 'string' ? s.signal_mode : null) ??
      (typeof data?.params?.signal_mode === 'string' ? data.params.signal_mode : null);
    const kindByD = byKindGz;
    // garch_z mode: decision series is s.spread with enter_* bands
    if (mode === 'garch_z') {
      const hasBands = Array.isArray(s.enter_hi) && s.enter_hi.length === s.dates.length;
      return s.dates.map((dt, i) => {
        const z = s.spread[i] ?? 0;
        const kind = kindByD.get(dt);
        return {
          d: dt,
          spread_pts: z,
          enter_hi: hasBands && s.enter_hi![i] != null ? (s.enter_hi![i] as number) : null,
          enter_lo: hasBands && s.enter_lo![i] != null ? (s.enter_lo![i] as number) : null,
          exit_hi: hasBands && s.exit_hi![i] != null ? (s.exit_hi![i] as number) : null,
          exit_lo: hasBands && s.exit_lo![i] != null ? (s.exit_lo![i] as number) : null,
          long_pt: kind === 'long' ? z : null,
          short_pt: kind === 'short' ? z : null,
          close_pt: kind === 'close' ? z : null,
        };
      });
    }
    if (!s.garch_z?.length) return [];
    // regime2: stress gate = gz rolling 10/90 (gz_enter_*)
    if (mode === 'regime2') {
      const hasGz =
        Array.isArray(s.gz_enter_hi) && s.gz_enter_hi.length === s.dates.length;
      return s.dates.map((dt, i) => {
        const zRaw = s.garch_z![i];
        const z = zRaw == null || Number.isNaN(zRaw) ? 0 : (zRaw as number);
        const kind = kindByD.get(dt);
        return {
          d: dt,
          spread_pts: z,
          enter_hi: hasGz && s.gz_enter_hi![i] != null ? (s.gz_enter_hi![i] as number) : null,
          enter_lo: hasGz && s.gz_enter_lo![i] != null ? (s.gz_enter_lo![i] as number) : null,
          exit_hi: hasGz && s.gz_exit_hi?.[i] != null ? (s.gz_exit_hi![i] as number) : null,
          exit_lo: hasGz && s.gz_exit_lo?.[i] != null ? (s.gz_exit_lo![i] as number) : null,
          long_pt: kind === 'long' ? z : null,
          short_pt: kind === 'short' ? z : null,
          close_pt: kind === 'close' ? z : null,
        };
      });
    }
    // regime: garch_z + decision shock quantiles (same as FSM thresholds)
    const useShk =
      Array.isArray(s.shk_q10) && s.shk_q10.length === s.dates.length;
    return s.dates.map((dt, i) => {
      const zRaw = s.garch_z![i];
      const z = zRaw == null || Number.isNaN(zRaw) ? 0 : (zRaw as number);
      const kind = kindByD.get(dt);
      return {
        d: dt,
        spread_pts: z,
        q10: useShk ? scaleOpt(s.shk_q10?.[i], 1) : null,
        q20: useShk ? scaleOpt(s.shk_q20?.[i], 1) : null,
        q80: useShk ? scaleOpt(s.shk_q80?.[i], 1) : null,
        q90: useShk ? scaleOpt(s.shk_q90?.[i], 1) : null,
        long_pt: kind === 'long' ? z : null,
        short_pt: kind === 'short' ? z : null,
        close_pt: kind === 'close' ? z : null,
      };
    });
  }, [data, byKindGz]);

  /**
   * CT-IV spread chart — only decision-relevant overlays for the active signal_mode:
   * - regime: lvl_q* used by Fade/Mom FSM
   * - garch_z: raw CT-IV spread only (decision bands live on the GARCH-z chart)
   * - quantile: handled via signalChart (enter/exit on Spread)
   */
  const ivSpreadChart = useMemo(() => {
    const s = data?.signal;
    if (!s?.dates?.length) return [];
    const ivSeries = s.spread_iv ?? (levelScale === 100 ? s.spread : null);
    if (!ivSeries?.length) return [];
    const mode =
      (typeof s.signal_mode === 'string' ? s.signal_mode : null) ??
      (typeof data?.params?.signal_mode === 'string' ? data.params.signal_mode : null);
    const kindByD = byKindIv;

    if (isRegimeSignalMode(mode)) {
      const useLvl = Array.isArray(s.lvl_q10) && s.lvl_q10.length === s.dates.length;
      return s.dates.map((dt, i) => {
        const raw = ivSeries[i];
        const spreadPts = raw == null || Number.isNaN(raw) ? 0 : raw * 100;
        const kind = kindByD.get(dt);
        return {
          d: dt,
          spread_pts: spreadPts,
          q10: useLvl ? scaleOpt(s.lvl_q10?.[i], 100) : null,
          q25: useLvl ? scaleOpt(s.lvl_q25?.[i], 100) : null,
          q50: useLvl ? scaleOpt(s.lvl_q50?.[i], 100) : null,
          q75: useLvl ? scaleOpt(s.lvl_q75?.[i], 100) : null,
          q90: useLvl ? scaleOpt(s.lvl_q90?.[i], 100) : null,
          long_pt: kind === 'long' ? spreadPts : null,
          short_pt: kind === 'short' ? spreadPts : null,
          close_pt: kind === 'close' ? spreadPts : null,
        };
      });
    }

    // garch_z (and any other non-regime path here): no reference IV quantile bands —
    // those are not the live decision signal.
    return s.dates.map((dt, i) => {
      const raw = ivSeries[i];
      const spreadPts = raw == null || Number.isNaN(raw) ? 0 : raw * 100;
      const kind = kindByD.get(dt);
      return {
        d: dt,
        spread_pts: spreadPts,
        long_pt: kind === 'long' ? spreadPts : null,
        short_pt: kind === 'short' ? spreadPts : null,
        close_pt: kind === 'close' ? spreadPts : null,
      };
    });
  }, [data, byKindIv, levelScale]);

  const volRvActiveCompare = useMemo(
    () => VOL_RV_COMPARE_PRESETS.filter((p) => volRvCompareIds.includes(p.id)),
    [volRvCompareIds],
  );

  const callSkewActiveCompare = useMemo(
    () => CALL_SKEW_COMPARE_PRESETS.filter((p) => callSkewCompareIds.includes(p.id)),
    [callSkewCompareIds],
  );

  const callSkewCompareKeys = useMemo(
    () =>
      callSkewActiveCompare
        .filter((p) => !callSkewCompareIsPrimary(p, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn))
        .map((p) => `cmp_${p.id}`),
    [callSkewActiveCompare, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn],
  );

  const volRvCompareKeys = useMemo(
    () =>
      volRvActiveCompare
        .filter((p) => !volRvPrimaryMatchesCompare(p, volTilt, bookMode, shortStructure, effectiveShortStrike))
        .map((p) => `cmp_${p.id}`),
    [volRvActiveCompare, volTilt, bookMode, shortStructure, effectiveShortStrike],
  );

  const navChart = useMemo(() => {
    if (!data?.nav?.length) return [];
    const kindByD = byKind;
    const step1ByD = new Map((data.ablation?.step1_eod_vanilla ?? []).map((p) => [p.d, p.nav]));
    const step2ByD = new Map((data.ablation?.step2_long_threshold ?? []).map((p) => [p.d, p.nav]));
    const day = (v: unknown) => String(v ?? '').slice(0, 10);
    const overlayMaps = new Map<string, Map<string, number>>();
    for (const p of volRvActiveCompare) {
      if (volRvPrimaryMatchesCompare(p, volTilt, bookMode, shortStructure, effectiveShortStrike)) continue;
      const series = volRvOverlayNav[p.id];
      if (!series?.length) continue;
      overlayMaps.set(
        p.id,
        new Map(
          series
            .map((x) => [day(x.d), Number(x.nav)] as const)
            .filter((x) => x[0] && Number.isFinite(x[1])),
        ),
      );
    }
    for (const p of callSkewActiveCompare) {
      if (callSkewCompareIsPrimary(p, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn)) continue;
      const series = callSkewOverlayNav[p.id];
      if (!series?.length) continue;
      overlayMaps.set(
        p.id,
        new Map(
          series
            .map((x) => [day(x.d), Number(x.nav)] as const)
            .filter((x) => x[0] && Number.isFinite(x[1])),
        ),
      );
    }
    return data.nav.map((r) => {
      const dKey = day(r.d);
      const kind = kindByD.get(r.d) ?? kindByD.get(dKey);
      const sos = r.sos;
      const row: Record<string, string | number | null> = {
        ...r,
        d: dKey || r.d,
        nav_step1: step1ByD.get(r.d) ?? step1ByD.get(dKey) ?? null,
        nav_step2: step2ByD.get(r.d) ?? step2ByD.get(dKey) ?? null,
        long_pt: kind === 'long' && sos != null ? sos : null,
        short_pt: kind === 'short' && sos != null ? sos : null,
        close_pt: kind === 'close' && sos != null ? sos : null,
      };
      for (const [id, byD] of overlayMaps) {
        const v = byD.get(dKey);
        row[`cmp_${id}`] = v != null && Number.isFinite(v) ? v : null;
      }
      return row;
    });
  }, [
    data,
    byKind,
    volRvActiveCompare,
    volRvOverlayNav,
    volTilt,
    bookMode,
    shortStructure,
    callSkewActiveCompare,
    callSkewOverlayNav,
    callSkewOtmDelta,
    callSkewVegaHedge,
    callSkewFilterOn,
  ]);

  const volRvDailyAttrChart = useMemo(() => {
    const a = data?.pnl_attribution;
    if (!a?.dates?.length) return [];
    return a.dates.map((d, i) => ({
      d,
      short: a.short_option_pnl[i] ?? 0,
      long: a.long_option_pnl[i] ?? 0,
      fut: a.futures_hedge_pnl[i] ?? 0,
      cost: -(a.transaction_cost[i] ?? 0),
      costVolBump: -(a.cost_option_vol_bump?.[i] ?? 0),
      costFix: -(a.cost_option_fix_tc?.[i] ?? 0),
      costPct: -(a.cost_option_pct?.[i] ?? 0),
      costFutures: -(a.cost_futures?.[i] ?? 0),
      net: a.net_pnl[i] ?? 0,
    }));
  }, [data]);

  const volRvCumAttrChart = useMemo(() => {
    if (!volRvDailyAttrChart.length) return [];
    let cShort = 0;
    let cLong = 0;
    let cFut = 0;
    let cCost = 0;
    let cVol = 0;
    let cFix = 0;
    let cPct = 0;
    let cFutCost = 0;
    let cNet = 0;
    return volRvDailyAttrChart.map((r) => {
      cShort += r.short;
      cLong += r.long;
      cFut += r.fut;
      cCost += r.cost;
      cVol += r.costVolBump;
      cFix += r.costFix;
      cPct += r.costPct;
      cFutCost += r.costFutures;
      cNet += r.net;
      return {
        d: r.d,
        short: cShort,
        long: cLong,
        fut: cFut,
        cost: cCost,
        costVolBump: cVol,
        costFix: cFix,
        costPct: cPct,
        costFutures: cFutCost,
        net: cNet,
      };
    });
  }, [volRvDailyAttrChart]);

  const volRvCostTotals = useMemo(() => {
    const s = data?.summary;
    if (!s) return null;
    return {
      total: s.total_cost ?? 0,
      volBump: s.total_cost_option_vol_bump ?? 0,
      fixTc: s.total_cost_option_fix_tc ?? 0,
      pct: s.total_cost_option_pct ?? 0,
      futures: s.total_cost_futures ?? 0,
      useVolBump: Boolean(data?.params?.use_vol_bump_tc),
      fixTcPts: Number(data?.params?.fix_tc ?? 0),
    };
  }, [data]);

  const isCalVol = strategyId.startsWith('equity_3_6_calendar_vol_');
  const isHomFamily = isHom || isHomStrategyId(strategyId);
  const isBasket = strategyId === 'qis_basket';
  const isAutocall = family === 'autocallable_snowball';
  const isTengbo = family === 'tengbo_huiying';

  const basketWeightChart = useMemo(() => {
    const rows = data?.basket?.weights;
    if (!rows?.length) return [] as Record<string, number | string>[];
    return rows;
  }, [data]);

  const basketWeightKeys = useMemo(() => {
    const mems = data?.basket?.members ?? [];
    return mems.map((m) => m.id);
  }, [data]);

  const basketComponentChart = useMemo(() => {
    const comps = data?.basket?.components;
    if (!comps?.length) return [] as Record<string, number | string>[];
    const byDate = new Map<string, Record<string, number | string>>();
    for (const c of comps) {
      for (const p of c.nav) {
        const row = byDate.get(p.d) ?? { d: p.d };
        row[c.id] = p.nav;
        byDate.set(p.d, row);
      }
    }
    return Array.from(byDate.values()).sort((a, b) => String(a.d).localeCompare(String(b.d)));
  }, [data]);
  const activeTenor =
    (typeof data?.params?.tenor_pair === 'string' ? data.params.tenor_pair : tenorPair) as QisTenorPair;
  const activeSide =
    (typeof data?.params?.side_mode === 'string' ? data.params.side_mode : sideMode) as QisSideMode;
  const activeSpread =
    (typeof data?.params?.spread_mode === 'string' ? data.params.spread_mode : spreadMode) as QisSpreadMode;
  const activeSignal =
    (typeof data?.params?.signal_mode === 'string'
      ? data.params.signal_mode
      : typeof data?.signal?.signal_mode === 'string'
        ? data.signal.signal_mode
        : signalMode) as QisSignalMode;

  const maxMetrics = data?.metrics?.max;
  useSyncAgentContext({
    viewName: 'QisView',
    moduleTag: 'qis',
    activeRunId: data?._cache?.run_id ? String(data._cache.run_id) : null,
    focusTarget: strategyId,
    activeParams: {
      strategy_id: strategyId,
      strategy_name: data?.strategy_name ?? null,
      family,
      signal_mode: activeSignal,
      tenor_pair: activeTenor,
      side_mode: activeSide,
      spread_mode: activeSpread,
      vol_universe: isVolRvLike ? volUniverse : null,
      vol_tilt: isVolRv ? volTilt : null,
      vol_book_mode: isVolRv ? bookMode : null,
      vol_short_structure: isVolRv ? shortStructure : null,
      vol_short_strike_mode: isVolRv ? effectiveShortStrike : null,
      // Explicit: QIS has no exchange margin engine in this app
      margin_model: 'none_in_repo',
    },
    kpiSummary: {
      loading,
      err: err || null,
      final_nav_multiple: data?.summary?.final_nav_multiple ?? null,
      final_nav: data?.summary?.final_nav ?? null,
      ann_return: maxMetrics?.ann_return ?? null,
      sharpe: maxMetrics?.sharpe ?? null,
      mdd: maxMetrics?.mdd ?? null,
      cache_hit: data?._cache?.hit ?? null,
      signal_impl_hint: isCalVol
        ? 'backend/engine/calendar_vol_strategy.py'
        : isCallSkew
          ? 'backend/engine/call_skew_strategy.py'
          : isVolRv
          ? 'backend/engine (csi300_vol_rv)'
          : null,
    },
  });

  const tenorLabel = CAL_VOL_TENORS.find((t) => t.key === activeTenor)?.label ?? activeTenor;
  const sideLabel = CAL_VOL_SIDES.find((s) => s.key === activeSide)?.label ?? activeSide;
  const spreadLabel = CAL_VOL_SPREADS.find((s) => s.key === activeSpread)?.label ?? activeSpread;
  const signalLabel = calVolSignalLabel(activeSignal);
  const sosLabel = isCalVol
    ? activeSignal === 'garch_z'
      ? `${tenorLabel} GARCH-z`
      : isRegime2SignalMode(activeSignal)
        ? activeSpread === 'iv2'
          ? `${tenorLabel} IV² · Regime`
          : `${tenorLabel} IV · Regime`
        : activeSpread === 'iv2'
          ? `${tenorLabel} IV² spread (var ×100)`
          : `${tenorLabel} IV spread (vol pts)`
    : 'SoS (pts)';
  const ivSpreadLabel = isCalVol
    ? activeSpread === 'iv2'
      ? `${tenorLabel} IV² spread (var ×100)`
      : `${tenorLabel} IV spread (vol pts)`
    : 'Spread (pts)';
  const showGarchSignalChart =
    isCalVol &&
    (activeSignal === 'garch_z' ||
      isRegimeSignalMode(activeSignal) ||
      isRegime2SignalMode(activeSignal));
  const showSpreadBandChart = isCalVol && !!data?.signal;
  const garchChartData =
    isRegimeSignalMode(activeSignal) ||
    activeSignal === 'garch_z' ||
    isRegime2SignalMode(activeSignal)
      ? garchZChart
      : signalChart;
  // Regime2 and quantile exit when Spread returns to q50; chart is signalChart.
  const spreadChartData =
    activeSignal === 'garch_z' || isRegimeSignalMode(activeSignal)
      ? ivSpreadChart
      : signalChart;
  const regimeShowMom = activeSignal === 'regime' || activeSignal === 'regime_momentum';
  const regimeShowFade = activeSignal === 'regime' || activeSignal === 'regime_fade';
  const regimeLevelYKeys = [
    'spread_pts',
    'q10',
    'q90',
    ...(regimeShowMom ? (['q25', 'q75'] as const) : []),
    'q50',
  ];
  const regimeShockYKeys = [
    'spread_pts',
    'q10',
    'q90',
    ...(regimeShowFade ? (['q20', 'q80'] as const) : []),
  ];

  const enterPct = data?.signal?.enter_q != null ? `${((1 - data.signal.enter_q) * 100).toFixed(0)}/${(data.signal.enter_q * 100).toFixed(0)}` : '10/90';
  const exitPct =
    data?.signal?.exit_lo_q != null && data?.signal?.exit_hi_q != null
      ? `${(data.signal.exit_lo_q * 100).toFixed(0)}–${(data.signal.exit_hi_q * 100).toFixed(0)}`
      : '40–60';

  const calVolDocs = useMemo(() => {
    if (!isCalVol) return null;
    const near = activeTenor === '1M-3M' ? '1M' : '3M';
    const far = activeTenor === '1M-3M' ? '3M' : '6M';
    const tNear = activeTenor === '1M-3M' ? '30/365' : '90/365';
    const tFar = activeTenor === '1M-3M' ? '90/365' : '180/365';
    const zWin =
      typeof data?.params?.z_window === 'number'
        ? data.params.z_window
        : 252;
    const spreadFormula =
      activeSpread === 'iv2'
        ? `Spread = IV_${near}² − IV_${far}²`
        : `Spread = IV_${near} − IV_${far}`;
    const spreadModeNote =
      activeSpread === 'iv2'
        ? '先 CT-IV 插值得到近/远端 IV，再平方后相减（IV² spread / variance diff）。'
        : '先 CT-IV 插值得到近/远端 IV，再做水平差（IV spread）。';
    const signalModeNote =
      activeSignal === 'garch_z'
        ? '对 ΔSpread 做 expanding GARCH(1,1)-t（预热 252 日、每 5 日重估参数，仅用截至当日历史）得到 garch_z；再对 garch_z 做滚动分位入场/出场（窗长默认 252，满半窗≈126 日即可出带；无未来数据；t−1 信号 → t close 成交）。'
        : isRegimeSignalMode(activeSignal)
          ? null
          : isRegime2SignalMode(activeSignal)
            ? '基线与 Quantile 完全相同（Spread 滚动 10/90 进；多头 Spread≤q50、空头 Spread≥q50 即平；无 crisis stop）。压力态：garch_z 连续 N 日越出其滚动 10/90 → 仅停新开，已有仓位仍按 Quantile 规则平仓。'
            : '直接对 Spread 做滚动分位入场/出场（无未来数据；t−1 信号 → t close 成交）。';

    /** Structured Regime v2 logic for the docs card (applies to every tenor/side/spread/universe). */
    const regimeBookLabel =
      activeSignal === 'regime_momentum'
        ? 'Momentum only'
        : activeSignal === 'regime_fade'
          ? 'Mean-reversion only'
          : 'Both (Mom + Fade)';
    const regimeLogic =
      isRegimeSignalMode(activeSignal)
        ? {
            title: `信号层 · Regime v2 · ${regimeBookLabel}`,
            intro:
              `在当前 CT-IV ${activeSpread === 'iv2' ? 'IV²' : 'IV'} Spread（${tenorLabel}）上，` +
              (activeSignal === 'regime_momentum'
                ? '仅启用 Momentum 开仓（Fade 入场关闭）。'
                : activeSignal === 'regime_fade'
                  ? '仅启用 Fade / mean-reversion 开仓（Momentum 入场关闭）。'
                  : '用水平分位 + garch_z 冲击分位切换 Fade / Momentum；空仓时 Momentum 优先于 Fade。') +
              '分位均为过去 ' +
              String(
                typeof data?.params?.z_window === 'number' ? data.params.z_window : 252,
              ) +
              ' 日、shift(1)（无未来函数）。执行：t 收盘出信号 → t+1 收盘成交。' +
              'Book 选择与 side_mode / tenor / spread / universe 正交组合。',
            bullets: [
              '状态变量：S = Spread；z = expanding GARCH(1,1)-t 标准化残差（garch_z）；z_{t−1} = 前日 z。',
              ...(activeSignal !== 'regime_fade'
                ? [
                    'Momentum 开仓（优先）：上侧 q75 < S ≤ q90 且 z > q90 → Reverse(−1)；下侧 q10 ≤ S < q25 且 z < q10 → Normal(+1)。',
                    'Momentum 平仓（任一触发）：持仓≥2 日后 S 穿过 q50 均值；冲击反向穿过极端 q10/q90；空间止盈 S 出 q01/q99；最长持有 12 日 → 冷却 3 日。',
                  ]
                : []),
              ...(activeSignal !== 'regime_momentum'
                ? [
                    'Fade 开仓：S > q90 且 z≤q80 且 z_{t−1}≤q80 → Normal(+1)；S < q10 且 z≥q20 且 z_{t−1}≥q20 → Reverse(−1)（双日冲击收敛，避免硬抗突破）。',
                    'Fade 平仓：S 穿过 q50；危机熔断（持仓方向继续恶化且冲击极端）；Reverse 最长 20 日 → 冷却 3 日。',
                  ]
                : []),
              '预算：Fade 远端美元 Vega = 1% NAV；Momentum = 0.8% NAV（按成交日 regime_mode 选预算）。',
            ],
          }
        : null;

    let sideBlock: { title: string; body: string };
    if (activeSide === 'long_only') {
      sideBlock = {
        title: 'side_mode = long_only（Only Long+Close）',
        body:
          `只做 Normal(+1) = 空近端 / 多远端（${tenorLabel}：空${near}多${far}），整体偏 short gamma / short front vol；` +
          '忽略所有 Reverse(−1) 开仓，平仓（exit 带 → 0）始终允许。Reverse max_hold 在此模式下不触发。',
      };
    } else if (activeSide === 'short_only') {
      sideBlock = {
        title: 'side_mode = short_only（Only Short+Close）',
        body:
          `只做 Reverse(−1) = 多近端 / 空远端（${tenorLabel}：多${near}空${far}），腿向与 Normal 相反；` +
          '忽略 +1；平仓始终允许；Reverse 最长 20 交易日强制平。',
      };
    } else {
      sideBlock = {
        title: 'side_mode = both（Long+Short）',
        body:
          `两侧都做：Normal(+1)=空${near}/多${far}；Reverse(−1)=多${near}/空${far}。` +
          'Reverse 最长 20 交易日；不是事后把 both 的 NAV 切片，而是信号层过滤后整段回测。',
      };
    }

    const uniMap: Record<string, string> = {
      '50': '上证50 · HO / IH / 000016 · 乘数 300',
      '300': '沪深300 · IO / IF / 000300 · 乘数 300',
      '1000': '中证1000 · MO / IM / 000852 · 乘数 200',
    };

    const budgetNote =
      isRegimeSignalMode(activeSignal)
        ? '远端美元 Vega 预算：Fade = 1% NAV / vol-pt，Momentum = 0.8% NAV / vol-pt（按成交日 regime_mode 切换）；'
        : '远端美元 Vega 预算 = 1% NAV / vol-pt；';

    return {
      near,
      far,
      tNear,
      tFar,
      zWin,
      spreadFormula,
      spreadModeNote,
      signalModeNote,
      regimeLogic,
      budgetNote,
      sideBlock,
      universeLine: uniMap[universe] ?? universe,
    };
  }, [isCalVol, activeTenor, activeSide, activeSpread, activeSignal, tenorLabel, universe, data?.params?.z_window]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-[#000066] flex items-center gap-2">
            <Layers size={18} className="text-[#000066]" />
            Systematic Trading Strategies
          </h2>
          <p className="text-[11px] text-slate-500 max-w-3xl mt-1">
            QIS：Vol RV、Call Skew、Higher Order Risk，以及 Carry / Calendar Vol / Basket。
            缓存 <code className="font-mono">qis_results.sqlite</code>。
          </p>
        </div>
        <div className="flex flex-col items-stretch sm:items-end gap-2 min-w-0">
          <div className="flex flex-wrap items-center justify-end gap-2">
            <select
              className="px-3 py-1.5 text-xs font-bold border border-slate-200 rounded-md bg-slate-50 text-[#000066] disabled:opacity-60"
              value={isHom ? HIGHER_ORDER_RISK : family}
              disabled={loading}
              onChange={(e) => {
                const raw = e.target.value;
                const next = (raw === HIGHER_ORDER_RISK ? homFamily : raw) as FamilyKey;
                setFamily(next);
                setData(null);
                setErr(null);
                if (next === 'csi300_vol_rv_otm4') {
                  setShortStrikeMode('otm4');
                  if (volTilt === 'balanced') {
                    setLambdaTilt(VOL_RV_OTM4_BALANCED_LEVERAGE.lambda_tilt);
                    setLMin(VOL_RV_OTM4_BALANCED_LEVERAGE.l_min);
                    setLMax(VOL_RV_OTM4_BALANCED_LEVERAGE.l_max);
                  }
                } else if (next === 'csi300_vol_rv') {
                  setShortStrikeMode('atm');
                  const preset = VOL_RV_STYLE_PRESETS[volTilt];
                  setLambdaTilt(preset.lambda_tilt);
                  setLMin(preset.l_min);
                  setLMax(preset.l_max);
                }
              }}
            >
              <option value="cross_calendar_carry">Cross Calendar Carry</option>
              <option value="calendar_vol">Equity Calendar Vol</option>
              <option value="csi300_vol_rv">Vol RV</option>
              <option value="csi300_vol_rv_otm4">Vol RV OTM4 Calls</option>
              <option value="qis_call_skew">Call Skew</option>
              <option value={HIGHER_ORDER_RISK}>Higher Order Risk</option>
              <option value="qis_basket">QIS Basket</option>
              <option value="autocallable_snowball">Autocallable Snowball</option>
              <option value="tengbo_huiying">腾波慧盈</option>
            </select>
            <button
              type="button"
              disabled={loading}
              onClick={(e) => load(e.shiftKey)}
              className={`inline-flex items-center gap-1 px-3 py-1.5 text-xs font-bold rounded-md disabled:opacity-60 ${
                paramsDirty
                  ? 'bg-[#FFF100] text-[#000066] hover:brightness-95'
                  : 'bg-[#000066] text-white'
              }`}
              title={
                paramsDirty
                  ? '应用 OTM δ / thr / fee / slip（及止损数值）并加载。按住 Shift 强制重算覆盖缓存。'
                  : '重新加载（优先读库）。按住 Shift 强制重算覆盖缓存。'
              }
            >
              <RefreshCw size={12} className={loading ? 'animate-spin' : undefined} />{' '}
              {paramsDirty ? 'Refresh 应用细调' : 'Refresh'}
            </button>
            {(isCalVol || isVolRvLike) && (
              <a
                href={qisHoldingsExcelUrl(
                  strategyId,
                  252,
                  tenorPair,
                  sideMode,
                  spreadMode,
                  signalMode,
                  stopOn,
                  maxDdPct / 100,
                  reboundRatio,
                  isVolRvLike
                    ? {
                        universe: volUniverse,
                        tilt: volTilt,
                        book_mode: bookMode,
                        short_structure: shortStructure,
                        short_strike_mode: effectiveShortStrike,
                        target_otm_delta: callSkewFetchDelta,
                        vega_hedge_open: isCallSkew ? callSkewVegaHedge : undefined,
                        iv_spread_filter_enabled: callSkewFilterOn ? true : undefined,
                        iv_spread_max: callSkewFilterOn ? callSkewIvSpreadMax : undefined,
                        long_delta_threshold: longDeltaThr,
                        lambda_tilt: lambdaTilt,
                        l_min: lMin,
                        l_max: lMax,
                        hedger_mode: hedgerMode,
                        ...volRvCostParams,
                      }
                    : undefined,
                )}
                className={`inline-flex items-center gap-1 px-3 py-1.5 text-xs font-bold rounded-md border border-slate-200 bg-white text-[#000066] hover:bg-slate-50 ${
                  loading ? 'pointer-events-none opacity-60' : ''
                }`}
                title="下载日终持仓 Excel（期权收盘价 / 期货收盘价）。Vol RV 会现场重算，可能需要几分钟。"
              >
                <Download size={12} /> Holdings.xlsx
              </a>
            )}
          </div>
          {family === 'cross_calendar_carry' && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end w-full max-w-3xl">
              <div className="flex items-center gap-1.5">
                <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Open</span>
                <div className="flex rounded-md border border-slate-200 overflow-hidden">
                  {[
                    { n: 1, label: 'Daily' },
                    { n: 5, label: '5d' },
                    { n: 21, label: '21d' },
                  ].map((opt) => (
                    <button
                      key={opt.n}
                      type="button"
                      disabled={loading}
                      onClick={() => setCarryOpenEveryN(opt.n)}
                      className={segBtnClass(carryOpenEveryN === opt.n, loading)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
              <label className="flex items-center gap-1 text-[10px] text-slate-500">
                n_roll
                <input
                  type="number"
                  min={0}
                  max={20}
                  step={1}
                  disabled={loading}
                  value={carryNRoll}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (Number.isFinite(v) && v >= 0 && v <= 20) setCarryNRoll(Math.round(v));
                  }}
                  className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                />
              </label>
              <label className="flex items-center gap-1 text-[10px] text-slate-500">
                budget
                <input
                  type="number"
                  min={0.01}
                  max={1}
                  step={0.01}
                  disabled={loading}
                  value={Number(carryBudgetFrac.toFixed(4))}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (Number.isFinite(v) && v > 0.005 && v <= 1) setCarryBudgetFrac(v);
                  }}
                  className="w-16 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                />
              </label>
              <label className="flex items-center gap-1 text-[10px] text-slate-500">
                min DTE
                <input
                  type="number"
                  min={1}
                  max={60}
                  step={1}
                  disabled={loading}
                  value={carryShortMinDte}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (Number.isFinite(v) && v >= 1 && v <= 60) setCarryShortMinDte(Math.round(v));
                  }}
                  className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                />
              </label>
            </div>
          )}
          {family === 'qis_basket' && (
            <QisBasketBuilder disabled={loading} onChange={onBasketBuild} />
          )}
          {family === 'tengbo_huiying' && (
            <div className="flex flex-col gap-1.5 w-full max-w-4xl">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Mode</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {([
                      { key: 'book' as QisTengboMode, label: '滚动批次' },
                      { key: 'cohort' as QisTengboMode, label: '单批次' },
                    ]).map((m) => (
                      <button
                        key={m.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setTbMode(m.key)}
                        className={segBtnClass(tbMode === m.key, loading)}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Option</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setTbEnableOption(true)}
                      className={segBtnClass(tbEnableOption, loading)}
                    >
                      MO Put On
                    </button>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setTbEnableOption(false)}
                      className={segBtnClass(!tbEnableOption, loading)}
                    >
                      Off
                    </button>
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">止盈</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setTbEnableTp(true)}
                      className={segBtnClass(tbEnableTp, loading)}
                    >
                      On
                    </button>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setTbEnableTp(false)}
                      className={segBtnClass(!tbEnableTp, loading)}
                    >
                      Off
                    </button>
                  </div>
                </div>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  TP%
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[11px]"
                    value={tbTakeProfitPa}
                    disabled={loading}
                    onChange={(e) => setTbTakeProfitPa(Number(e.target.value))}
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Fee%
                  <input
                    type="number"
                    step="0.005"
                    min="0"
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[11px]"
                    value={tbFeePa}
                    disabled={loading}
                    onChange={(e) => setTbFeePa(Number(e.target.value))}
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  MMF%
                  <input
                    type="number"
                    step="0.005"
                    min="0"
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[11px]"
                    value={tbMmfRate}
                    disabled={loading}
                    onChange={(e) => setTbMmfRate(Number(e.target.value))}
                  />
                </label>
              </div>
              <div className="text-[10px] text-slate-400 text-right">
                标的：沪深300 IF + 中证1000 IM · 次月合约分批建仓 · notebook 腾波慧盈复现
              </div>
            </div>
          )}
          {family === 'autocallable_snowball' && (
            <div className="flex flex-col gap-1.5 w-full max-w-4xl">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Method</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setAcStrategyType('citic')}
                      className={segBtnClass(acStrategyType === 'citic', loading)}
                    >
                      CITIC 波动生息
                    </button>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setAcStrategyType('merqube_caie');
                        if (acMarket === 'CN') {
                          setAcVolTarget(0.3);
                        } else {
                          setAcVolTarget(0.35);
                        }
                      }}
                      className={segBtnClass(acStrategyType === 'merqube_caie', loading)}
                    >
                      MerQube / CAIE
                    </button>
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Market</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(['CN', 'US'] as QisAutocallMarket[]).map((m) => (
                      <button
                        key={m}
                        type="button"
                        disabled={loading}
                        onClick={() => {
                          setAcMarket(m);
                          const next = m === 'CN' ? 'CN-300' : 'US-ES';
                          setAcUniverse(next);
                          setAcVolTarget(m === 'CN' ? 0.3 : 0.35);
                        }}
                        className={segBtnClass(acMarket === m, loading)}
                      >
                        {m === 'CN' ? 'A股 CN' : '美股 US'}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Underlying</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(acMarket === 'CN' ? AUTOCALL_UNIVERSES_CN : AUTOCALL_UNIVERSES_US).map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setAcUniverse(u.key)}
                        className={segBtnClass(acUniverse === u.key, loading)}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              {acStrategyType === 'citic' ? (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Preset</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {[1, 2, 3, 4, 5].map((p) => (
                      <button
                        key={p}
                        type="button"
                        disabled={loading}
                        onClick={() => setAcPreset(p)}
                        className={segBtnClass(acPreset === p, loading)}
                      >
                        优选{p}号
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                  <label className="flex items-center gap-1 text-[10px] text-slate-500">
                    σ_T
                    <input
                      type="number"
                      min={0.1}
                      max={0.6}
                      step={0.01}
                      disabled={loading}
                      value={acVolTarget}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (Number.isFinite(v) && v > 0) setAcVolTarget(v);
                      }}
                      className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                    />
                  </label>
                  <label className="flex items-center gap-1 text-[10px] text-slate-500">
                    Deduction
                    <input
                      type="number"
                      min={0}
                      max={0.15}
                      step={0.005}
                      disabled={loading}
                      value={acDeduction}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (Number.isFinite(v) && v >= 0) setAcDeduction(v);
                      }}
                      className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                    />
                  </label>
                  <label className="flex items-center gap-1 text-[10px] text-slate-500">
                    Coupon barrier
                    <input
                      type="number"
                      min={0.4}
                      max={1}
                      step={0.05}
                      disabled={loading}
                      value={acCouponBarrier}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (Number.isFinite(v) && v > 0) setAcCouponBarrier(v);
                      }}
                      className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                    />
                  </label>
                </div>
              )}
            </div>
          )}
          {isVolRvLike && (
            <div className="flex flex-col gap-1.5 w-full max-w-3xl">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Index</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {VOL_RV_UNIVERSES.map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setVolUniverse(u.key)}
                        className={segBtnClass(volUniverse === u.key, loading)}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                </div>
                {isCallSkew && (
                  <>
                  <span
                    className="px-2 py-0.5 text-[10px] font-bold rounded-md border border-[#000066]/20 bg-[#000066]/[0.04] text-[#000066]"
                    title={
                      callSkewVegaHedge
                        ? `Daily open tilts lots to offset live-book vega; rich side from ATM−OTM IV vs past ${252} sessions`
                        : `Near-month long ATM call / short ${callSkewDeltaLabel(callSkewOtmDelta)} call, vega-neutral at open`
                    }
                  >
                    Long ATM Call / Short {callSkewDeltaLabel(callSkewOtmDelta)} Call ·{' '}
                    {callSkewVegaHedge ? 'vega hedge open' : 'vega-neutral'}
                    {callSkewFilterOn ? ` · IV过滤≥${callSkewIvSpreadMax}` : ''} · 1M
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Open</span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      <button
                        type="button"
                        disabled={loading}
                        title="每日固定开仓，开仓日 vega 中性"
                        onClick={() => setCallSkewVegaHedge(false)}
                        className={segBtnClass(!callSkewVegaHedge, loading)}
                      >
                        固定
                      </button>
                      <button
                        type="button"
                        disabled={loading}
                        title="在固定开仓上调整手数，对冲台账剩余 vega"
                        onClick={() => setCallSkewVegaHedge(true)}
                        className={segBtnClass(callSkewVegaHedge, loading)}
                      >
                        对冲开仓
                      </button>
                    </div>
                  </div>
                  {!callSkewVegaHedge && (
                    <div className="flex items-center gap-1.5">
                      <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">IV过滤</span>
                      <div className="flex rounded-md border border-slate-200 overflow-hidden">
                        <button
                          type="button"
                          disabled={loading}
                          title="老版本：每日固定开仓"
                          onClick={() => setCallSkewIvFilter(false)}
                          className={segBtnClass(!callSkewIvFilter, loading)}
                        >
                          关闭
                        </button>
                        <button
                          type="button"
                          disabled={loading}
                          title="ATM−OTM 大于等于阈值时当天不开新仓"
                          onClick={() => setCallSkewIvFilter(true)}
                          className={segBtnClass(callSkewIvFilter, loading)}
                        >
                          开启
                        </button>
                      </div>
                      <label className="flex items-center gap-1 text-[10px] text-slate-500">
                        阈值
                        <input
                          type="number"
                          step={0.001}
                          disabled={loading || !callSkewIvFilter}
                          value={callSkewIvSpreadMax}
                          onChange={(e) => {
                            const v = Number(e.target.value);
                            if (Number.isFinite(v)) setCallSkewIvSpreadMax(v);
                          }}
                          className="w-16 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                          title="绝对 IV 差，与 ATM−OTM 同口径。改完后点 Refresh 重新回测。"
                        />
                      </label>
                    </div>
                  )}
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">OTM Δ</span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {CALL_SKEW_OTM_DELTAS.map((d) => (
                        <button
                          key={d}
                          type="button"
                          disabled={loading}
                          title={`卖出近月 ${callSkewDeltaLabel(d)} call（${d.toFixed(1)}）`}
                          onClick={() => setCallSkewOtmDelta(d)}
                          className={segBtnClass(Math.abs(callSkewOtmDelta - d) < 1e-9, loading)}
                        >
                          {callSkewDeltaLabel(d)}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                      Compare
                    </span>
                    <div className="flex flex-wrap rounded-md border border-slate-200 overflow-hidden">
                      {CALL_SKEW_COMPARE_PRESETS.filter(
                        (p) => p.kind !== 'filter' || !callSkewVegaHedge,
                      ).map((p) => {
                        const selected = callSkewCompareIds.includes(p.id);
                        const isPrimary = callSkewCompareIsPrimary(
                          p,
                          callSkewOtmDelta,
                          callSkewVegaHedge,
                          callSkewFilterOn,
                        );
                        return (
                          <button
                            key={p.id}
                            type="button"
                            disabled={isPrimary}
                            title={
                              isPrimary
                                ? `${p.hint}（当前主曲线，无需叠加）`
                                : `叠加净值：${p.hint}（优先读结果库缓存）`
                            }
                            onClick={() => {
                              setCallSkewCompareIds((prev) =>
                                prev.includes(p.id)
                                  ? prev.filter((x) => x !== p.id)
                                  : [...prev, p.id],
                              );
                            }}
                            className={`${segBtnClass(selected || isPrimary, isPrimary)} ${
                              isPrimary ? 'opacity-70 cursor-default' : ''
                            }`}
                            style={
                              selected || isPrimary
                                ? { boxShadow: `inset 0 -2px 0 ${p.color}` }
                                : undefined
                            }
                          >
                            {p.label}
                            {isPrimary ? ' · 主' : ''}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  </>
                )}
                {isVolRv && (
                <>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Tilt</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {VOL_RV_TILTS.map((t) => (
                      <button
                        key={t.key}
                        type="button"
                        disabled={loading}
                        title={
                          t.key === 'carry'
                            ? '默认近端卖权极端：short_only'
                            : t.key === 'defensive'
                              ? '默认远端买权极端：long_only'
                              : '默认双侧：both'
                        }
                        onClick={() => applyVolTiltPreset(t.key)}
                        className={segBtnClass(volTilt === t.key, loading)}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Book</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {VOL_RV_BOOK_MODES.map((m) => (
                      <button
                        key={m.key}
                        type="button"
                        disabled={loading}
                        title={m.hint}
                        onClick={() => setBookMode(m.key)}
                        className={segBtnClass(bookMode === m.key, loading)}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>
                </div>
                {bookMode !== 'long_only' && !isVolRvOtm4 && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                      Strike
                    </span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {VOL_RV_SHORT_STRIKE_MODES.map((m) => (
                        <button
                          key={m.key}
                          type="button"
                          disabled={loading}
                          title={m.hint}
                          onClick={() => {
                            setShortStrikeMode(m.key);
                            if (m.key === 'otm4' && shortStructure === 'put') {
                              setShortStructure('call');
                            }
                          }}
                          className={segBtnClass(shortStrikeMode === m.key, loading)}
                        >
                          {m.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {isVolRvOtm4 && bookMode !== 'long_only' && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                      Strike
                    </span>
                    <span
                      className="px-2 py-0.5 text-[10px] font-bold rounded-md border border-pink-200 bg-pink-50 text-pink-700"
                      title="Standalone OTM4 Calls strategy — short_strike_mode fixed to otm4"
                    >
                      OTM4 Calls
                    </span>
                  </div>
                )}
                {bookMode === 'short_only' && effectiveShortStrike === 'atm' && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                      Short
                    </span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {VOL_RV_SHORT_STRUCTURES.map((m) => (
                        <button
                          key={m.key}
                          type="button"
                          disabled={loading}
                          title={m.hint}
                          onClick={() => setShortStructure(m.key)}
                          className={segBtnClass(shortStructure === m.key, loading)}
                        >
                          {m.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                    Compare
                  </span>
                  <div className="flex flex-wrap rounded-md border border-slate-200 overflow-hidden">
                    {VOL_RV_COMPARE_PRESETS.map((p) => {
                      const selected = volRvCompareIds.includes(p.id);
                      const isPrimary = volRvPrimaryMatchesCompare(p, volTilt, bookMode, shortStructure, effectiveShortStrike);
                      return (
                        <button
                          key={p.id}
                          type="button"
                          disabled={isPrimary}
                          title={
                            isPrimary
                              ? `${p.hint}（当前主曲线，无需叠加）`
                              : p.kind === 'benchmark'
                                ? `叠加基准：${p.hint}`
                                : `叠加净值：${p.hint}（用该 Tilt 默认 λ/L，优先读结果库缓存）`
                          }
                          onClick={() => {
                            setVolRvCompareIds((prev) =>
                              prev.includes(p.id)
                                ? prev.filter((x) => x !== p.id)
                                : [...prev, p.id],
                            );
                          }}
                          className={`${segBtnClass(selected || isPrimary, isPrimary)} ${
                            isPrimary ? 'opacity-70 cursor-default' : ''
                          }`}
                          style={
                            selected || isPrimary
                              ? { boxShadow: `inset 0 -2px 0 ${p.color}` }
                              : undefined
                          }
                        >
                          {p.label}
                          {isPrimary ? ' · 主' : ''}
                        </button>
                      );
                    })}
                  </div>
                </div>
                </>
                )}
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Hedger</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => setHedgerMode('eod_close')}
                      className={segBtnClass(hedgerMode === 'eod_close', loading)}
                    >
                      EOD Close
                    </button>
                    <button
                      type="button"
                      disabled
                      title="Awaiting intraday bars"
                      className={segBtnClass(hedgerMode === 'intraday_curve', true)}
                    >
                      Intraday
                    </button>
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                {isVolRv && (
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    bookMode === 'short_only' ? 'text-slate-300' : 'text-slate-500'
                  }`}
                  title={bookMode === 'short_only' ? '近端卖权书不使用远端 OTM Δ' : '远端买权目标 |delta|'}
                >
                  OTM Δ
                  <input
                    type="number"
                    min={0.05}
                    max={0.4}
                    step={0.01}
                    disabled={loading || bookMode === 'short_only'}
                    value={targetOtmDelta}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0.01 && v < 0.5) setTargetOtmDelta(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                  />
                </label>
                )}
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    !isCallSkew && bookMode === 'short_only' ? 'text-slate-300' : 'text-slate-500'
                  }`}
                  title={
                    isCallSkew
                      ? 'Call Skew 每日 flatten 近月合计 Dollar Δ'
                      : bookMode === 'short_only'
                      ? '近端卖权书只用空头腿 flatten hedge'
                      : '远端净 delta 超过阈值才再对冲；对冲合约用对应期限期货'
                  }
                >
                  Long Δ thr
                  <input
                    type="number"
                    min={0}
                    max={0.5}
                    step={0.01}
                    disabled={loading || (!isCallSkew && bookMode === 'short_only')}
                    value={longDeltaThr}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0 && v <= 1) setLongDeltaThr(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                  />
                </label>
                {isVolRv && (
                <>
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    bookMode === 'short_only' ? 'text-slate-300' : 'text-slate-500'
                  }`}
                  title="权利金逆向杠杆 λ；short_only 不调远端规模"
                >
                  λ
                  <input
                    type="number"
                    min={0.05}
                    max={5}
                    step={0.05}
                    disabled={loading || bookMode === 'short_only'}
                    value={lambdaTilt}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0) setLambdaTilt(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                  />
                </label>
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    bookMode === 'short_only' ? 'text-slate-300' : 'text-slate-500'
                  }`}
                >
                  Lmin
                  <input
                    type="number"
                    min={0.05}
                    max={10}
                    step={0.05}
                    disabled={loading || bookMode === 'short_only'}
                    value={lMin}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0) setLMin(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                  />
                </label>
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    bookMode === 'short_only' ? 'text-slate-300' : 'text-slate-500'
                  }`}
                >
                  Lmax
                  <input
                    type="number"
                    min={0.05}
                    max={10}
                    step={0.05}
                    disabled={loading || bookMode === 'short_only'}
                    value={lMax}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0) setLMax(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                  />
                </label>
                </>
                )}
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">
                    Vol-bump TC
                  </span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(
                      [
                        { on: false, label: 'Off' },
                        { on: true, label: 'On' },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={String(opt.on)}
                        type="button"
                        disabled={loading}
                        onClick={() => setUseVolBumpTc(opt.on)}
                        className={segBtnClass(useVolBumpTc === opt.on, loading)}
                        title="开启后按 B76(IV±bump) 与 level 之差 + fix_tc 计期权成本"
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
                <label
                  className={`flex items-center gap-1 text-[10px] ${
                    useVolBumpTc ? 'text-slate-500' : 'text-slate-300'
                  }`}
                >
                  Fix TC
                  <input
                    type="number"
                    min={0}
                    max={50}
                    step={0.05}
                    disabled={loading || !useVolBumpTc}
                    value={fixTcPts}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0) setFixTcPts(v);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066] disabled:opacity-40"
                    title="报价点数；仅 Vol-bump TC=On 时生效"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Opt fee%
                  <input
                    type="number"
                    min={0}
                    max={5}
                    step={0.01}
                    disabled={loading}
                    value={optFeePct * 100}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0) setOptFeePct(v / 100);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                    title="期权名义比例手续费（与 vol-bump 叠加）"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Opt slip%
                  <input
                    type="number"
                    min={0}
                    max={5}
                    step={0.01}
                    disabled={loading}
                    value={optSlipPct * 100}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0) setOptSlipPct(v / 100);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Fut fee%
                  <input
                    type="number"
                    min={0}
                    max={5}
                    step={0.01}
                    disabled={loading}
                    value={futFeePct * 100}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0) setFutFeePct(v / 100);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Fut slip%
                  <input
                    type="number"
                    min={0}
                    max={5}
                    step={0.01}
                    disabled={loading}
                    value={futSlipPct * 100}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v >= 0) setFutSlipPct(v / 100);
                    }}
                    className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
              </div>
            </div>
          )}
          {isHom && (
            <div className="flex flex-col gap-1.5 w-full max-w-3xl">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Strategy</span>
                  <div className="flex flex-wrap rounded-md border border-slate-200 overflow-hidden">
                    {HOM_STRATEGY_OPTS.map((s) => (
                      <button
                        key={s.key}
                        type="button"
                        disabled={loading}
                        onClick={() => {
                          setHomFamily(s.key);
                          setFamily(s.key);
                          setData(null);
                          setErr(null);
                        }}
                        className={segBtnClass(family === s.key, loading)}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Index</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {HOM_UNIVERSES.map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setHomUniverse(u.key)}
                        className={segBtnClass(homUniverse === u.key, loading)}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Rebal</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {HOM_REBALANCES.map((r) => (
                      <button
                        key={r.key}
                        type="button"
                        disabled={loading}
                        onClick={() => {
                          setHomRebalance(r.key);
                          if (r.key === 'daily') setHomInventory('overlapping');
                        }}
                        className={segBtnClass(homRebalance === r.key, loading)}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                </div>
                {family === 'qis_short_kurtosis' && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Preset</span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {HOM_KURT_PRESETS.map((p) => (
                        <button
                          key={p.key}
                          type="button"
                          disabled={loading}
                          onClick={() => {
                            setHomKurtPreset(p.key);
                            if (p.key === 'S1') {
                              setHomMinMny(0.85);
                              setHomMaxMny(1.15);
                              setHomPutLevCap(15);
                              setHomStressCap(5);
                            } else if (p.key === 'S2') {
                              setHomMinMny(0.9);
                              setHomMaxMny(1.1);
                              setHomPutLevCap(15);
                              setHomStressCap(5);
                            } else {
                              setHomMinMny(0.9);
                              setHomMaxMny(1.1);
                              setHomPutLevCap(3);
                              setHomStressCap(1);
                            }
                          }}
                          className={segBtnClass(homKurtPreset === p.key, loading)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {family === 'qis_kurt_corr_var_rv' && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Corridor</span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {HOM_CORRIDOR_PRESETS.map((p) => (
                        <button
                          key={p.key}
                          type="button"
                          disabled={loading}
                          onClick={() => setHomCorridorPreset(p.key)}
                          className={segBtnClass(homCorridorPreset === p.key, loading)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {family === 'qis_kurt_term_structure' && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Tenor</span>
                    <div className="flex rounded-md border border-slate-200 overflow-hidden">
                      {HOM_TS_PRESETS.map((p) => (
                        <button
                          key={p.key}
                          type="button"
                          disabled={loading}
                          onClick={() => setHomTsPreset(p.key)}
                          className={segBtnClass(homTsPreset === p.key, loading)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Inventory</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {(family === 'qis_kurt_term_structure'
                      ? HOM_INVENTORY
                      : HOM_INVENTORY.filter((p) => p.key !== 'ladder')
                    ).map((p) => (
                      <button
                        key={p.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setHomInventory(p.key)}
                        className={segBtnClass(homInventory === p.key, loading)}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Mny%
                  <input
                    type="number"
                    min={50}
                    max={99}
                    step={1}
                    disabled={loading}
                    value={Math.round(homMinMny * 100)}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v)) setHomMinMny(v / 100);
                    }}
                    className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                  –
                  <input
                    type="number"
                    min={101}
                    max={150}
                    step={1}
                    disabled={loading}
                    value={Math.round(homMaxMny * 100)}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v)) setHomMaxMny(v / 100);
                    }}
                    className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Put Lev
                  <input
                    type="number"
                    min={1}
                    max={50}
                    step={1}
                    disabled={loading}
                    value={homPutLevCap}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0) setHomPutLevCap(v);
                    }}
                    className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Stress Cap
                  <input
                    type="number"
                    min={0.5}
                    max={20}
                    step={0.5}
                    disabled={loading}
                    value={homStressCap}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      if (Number.isFinite(v) && v > 0) setHomStressCap(v);
                    }}
                    className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  />
                </label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500">
                  Shock%
                  <select
                    disabled={loading}
                    value={homShockPct}
                    onChange={(e) => setHomShockPct(Number(e.target.value))}
                    className="px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                  >
                    <option value={0.15}>15</option>
                    <option value={0.2}>20</option>
                    <option value={0.3}>30</option>
                    <option value={0.4}>40</option>
                  </select>
                </label>
              </div>
            </div>
          )}
          {family === 'calendar_vol' && (
            <div className="flex flex-col gap-1.5 w-full max-w-3xl">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Index</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_VOL_UNIVERSES.map((u) => (
                      <button
                        key={u.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setUniverse(u.key)}
                        className={segBtnClass(universe === u.key, loading)}
                      >
                        {u.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Tenor</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_VOL_TENORS.map((t) => (
                      <button
                        key={t.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setTenorPair(t.key)}
                        className={segBtnClass(tenorPair === t.key, loading)}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Side</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_VOL_SIDES.map((s) => (
                      <button
                        key={s.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setSideMode(s.key)}
                        className={segBtnClass(sideMode === s.key, loading)}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Spread</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_VOL_SPREADS.map((s) => (
                      <button
                        key={s.key}
                        type="button"
                        disabled={loading}
                        onClick={() => setSpreadMode(s.key)}
                        className={segBtnClass(spreadMode === s.key, loading)}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 justify-end">
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">子指数</span>
                  <div className="flex rounded-md border border-slate-200 overflow-hidden">
                    {CAL_VOL_SUBINDICES.map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        disabled={loading}
                        onClick={() => setSignalMode(s.id)}
                        className={segBtnClass(signalMode === s.id, loading)}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">策略</span>
                  <div className="flex rounded-md border border-[#000066]/30 overflow-hidden">
                    {CAL_VOL_STRATEGIES.map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        disabled={loading}
                        onClick={() => setSignalMode(s.id)}
                        className={segBtnClass(signalMode === s.id, loading)}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
                {stopApplies && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[9px] font-bold uppercase tracking-wide text-slate-400">Stop</span>
                    <button
                      type="button"
                      disabled={loading}
                      title="开仓后净值相对开仓日回撤到达阈值则平仓，并等到价差从极值收回后再恢复开仓"
                      onClick={() => setStopLoss((on) => !on)}
                      className={segBtnClass(stopLoss, loading)}
                    >
                      止损 {stopLoss ? 'ON' : 'OFF'}
                    </button>
                    {stopLoss && (
                      <>
                        <label className="flex items-center gap-1 text-[10px] text-slate-500">
                          回撤
                          <input
                            type="number"
                            min={1}
                            max={50}
                            step={1}
                            disabled={loading}
                            value={maxDdPct}
                            onChange={(e) => {
                              const v = Number(e.target.value);
                              if (Number.isFinite(v) && v > 0 && v < 80) setMaxDdPct(v);
                            }}
                            className="w-12 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                          />
                          %
                        </label>
                        <label className="flex items-center gap-1 text-[10px] text-slate-500">
                          反弹
                          <input
                            type="number"
                            min={0.05}
                            max={1}
                            step={0.05}
                            disabled={loading}
                            value={reboundRatio}
                            onChange={(e) => {
                              const v = Number(e.target.value);
                              if (Number.isFinite(v) && v > 0 && v <= 1) setReboundRatio(v);
                            }}
                            className="w-14 px-1 py-0.5 border border-slate-200 rounded text-[10px] font-bold text-[#000066]"
                          />
                        </label>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {paramsDirty && !loading && (
        <div className="text-[11px] text-[#000066] bg-[#FFF100]/40 border border-[#000066]/20 rounded px-3 py-2">
          已改细调数值（OTM δ / thr / fee / slip、止损%、Basket lookback/rebal）但尚未应用。改完后点{' '}
          <span className="font-bold">Refresh 应用细调</span>；切换策略 / Index / Method / Target vol / 子指数等会自动刷新。
        </div>
      )}
      {loading && (
        <div className="text-xs text-slate-500 flex items-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full bg-[#FFF100] animate-pulse" />
          {loadStatus}
        </div>
      )}
      {!loading && family === 'qis_basket' && !basketBuild.ready && (
        <div className="text-xs text-slate-500">{loadStatus}</div>
      )}
      {!loading && data?._cache && (
        <div className="text-[11px] text-slate-600 bg-slate-50 border border-slate-200 rounded px-3 py-2">
          结果落库复用：同参数首次成功回测写入 <code className="font-mono text-[10px]">qis_results.sqlite</code>
          ，之后直接读库不重跑引擎。仅细调数值（δ / thr / fee / slip 等）需点 Refresh；按住 Shift + Refresh 强制重算覆盖。
          <span className="font-mono text-[10px] text-slate-500 ml-1">
            cache {data._cache.hit ? 'HIT' : 'MISS'}/{data._cache.source ?? '?'}
            {data._cache.persisted ? ' · persisted' : ''}
          </span>
        </div>
      )}
      {err && !loading && (
        <div className="text-xs text-[#D20A10] bg-white border border-[#D20A10]/30 rounded p-2">{err}</div>
      )}

      {data && data.strategy_id === strategyId && (
        <>
          <div className="bg-white rounded-lg border border-slate-200 p-4 space-y-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="font-bold text-[#000066] text-sm">{data.strategy_name}</h3>
              <div className="text-[10px] font-mono text-slate-500">
                {data.summary?.start ?? '—'} → {data.summary?.end ?? '—'} · final ×
                {Number(data.summary?.final_nav_multiple ?? 0).toFixed(3)} · NAV{' '}
                {Number(data.summary?.final_nav ?? 0).toLocaleString('en-CN', { maximumFractionDigits: 0 })}
                {data.summary?.first_open ? ` · first open ${data.summary.first_open}` : ''}
                {typeof data.params?.z_window === 'number' ? ` · window=${data.params.z_window}d` : ''}
                {isCalVol
                  ? ` · tenor=${tenorLabel} · side=${sideLabel} · spread=${spreadLabel} · signal=${signalLabel}`
                  : ''}
                {isCallSkew
                  ? ` · u=${String(data.params.universe ?? volUniverse)} · δ=${String(data.params.target_otm_delta ?? CALL_SKEW_TARGET_OTM_DELTA)} · ${data.params.vega_hedge_open ? 'vega-hedge' : 'vega-neutral'}${data.params.iv_spread_filter_enabled ? ` · IV过滤≥${String(data.params.iv_spread_max ?? 0)}` : ''} · thr=${String(data.params.long_delta_threshold ?? longDeltaThr)}`
                  : isVolRv
                  ? ` · u=${String(data.params.universe ?? volUniverse)} · tilt=${String(data.params.tilt ?? volTilt)} · book=${String(data.params.book_mode ?? bookMode)} · sk=${String(data.params.short_strike_mode ?? effectiveShortStrike)}${(data.params.book_mode ?? bookMode) === 'short_only' && (data.params.short_strike_mode ?? effectiveShortStrike) === 'atm' ? ` · short=${String(data.params.short_structure ?? shortStructure)}` : ''} · δ=${String(data.params.target_otm_delta ?? targetOtmDelta)} · thr=${String(data.params.long_delta_threshold ?? longDeltaThr)} · λ=${String(data.params.lambda_tilt ?? lambdaTilt)}`
                  : ''}
                {isBasket
                  ? ` · ${String(data.params.method ?? basketBuild.method)} · tv=${(
                      Number(data.params.target_vol ?? basketBuild.targetVol) * 100
                    ).toFixed(0)}% · members=${Array.isArray(data.params.members) ? (data.params.members as string[]).length : basketBuild.confirmedCount}`
                  : ''}
                {isTengbo
                  ? ` · mode=${String(data.params?.mode ?? tbMode)} · opt=${data.params?.enable_option ? 'on' : 'off'} · tp=${data.params?.enable_take_profit ? 'on' : 'off'}`
                  : ''}
                {data._cache
                  ? ` · cache ${data._cache.hit ? 'HIT' : 'MISS'}/${data._cache.source ?? '?'}`
                  : ''}
              </div>
            </div>
            {calVolDocs ? (
              <div className="text-[11px] text-slate-700 leading-relaxed space-y-2.5 border-t border-slate-100 pt-3">
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                    回测数据
                  </div>
                  <p>
                    Wind close 库：期权 <code className="font-mono text-[10px]">mid_price←close</code>
                    （S_DQ_CLOSE，无 settle fallback）；期货只用 close。
                    执行时序：t−1 close 算信号 → t close 成交；持仓按次日 mid 差价 + 期货对冲 mark-to-market。
                    标的：{calVolDocs.universeLine}。成本 v1 不计；初始 NAV ¥
                    {(data.params.initial_nav / 1e8).toFixed(0)}亿。
                  </p>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                    价差构造
                  </div>
                  <p>
                    CT-IV：SVI otm，总方差对 T 插值（ACT/365），目标 T={calVolDocs.tNear}（{calVolDocs.near}）/
                    {calVolDocs.tFar}（{calVolDocs.far}）。
                    {calVolDocs.spreadModeNote}
                    公式 <code className="font-mono text-[10px]">{calVolDocs.spreadFormula}</code>。
                    滚动分位窗 {calVolDocs.zWin} 日（不含当日/未来）。
                  </p>
                </div>
                {calVolDocs.regimeLogic ? (
                  <div>
                    <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                      {calVolDocs.regimeLogic.title}
                    </div>
                    <p className="mb-1.5">{calVolDocs.regimeLogic.intro}</p>
                    <ul className="list-disc pl-4 space-y-1 text-slate-700">
                      {calVolDocs.regimeLogic.bullets.map((b, i) => (
                        <li key={`regime-logic-${i}`}>{b}</li>
                      ))}
                    </ul>
                  </div>
                ) : (
                  <div>
                    <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                      信号算子
                    </div>
                    <p>
                      {calVolDocs.signalModeNote}{' '}
                      {activeSignal === 'garch_z' ? (
                        <>
                          入场 {enterPct}；出场落入 {exitPct}% 带平仓。
                        </>
                      ) : (
                        <>
                          入场 {enterPct}（level &gt; hi → Normal/+1；&lt; lo → Reverse/−1）；
                          出场回到过去窗口 q50（多头 Spread ≤ q50，空头 Spread ≥ q50）。
                          Reverse max hold = 20 交易日。
                        </>
                      )}
                    </p>
                    {stopApplies && (
                      <p className="mt-1">
                        {stopOn
                          ? `止损开：持仓净值相对开仓日下跌 ${(maxDdPct).toFixed(0)}% 就在下一收盘平仓，并进入观察期（不再开新仓）。价差从开仓后的最不利点收回不利波幅的 ${(reboundRatio * 100).toFixed(0)}% 后，观察结束，恢复原信号。`
                          : '止损关。打开后，持仓净值相对开仓日回撤到阈值就平仓，并等到价差从最不利点反弹到设定比例再恢复开仓。'}
                      </p>
                    )}
                  </div>
                )}
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                    {calVolDocs.sideBlock.title}
                  </div>
                  <p>{calVolDocs.sideBlock.body}</p>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                    仓位 / 参数
                  </div>
                  <p>
                    tenor_pair=<code className="font-mono text-[10px]">{activeTenor}</code> ·
                    side_mode=<code className="font-mono text-[10px]">{activeSide}</code> ·
                    spread_mode=<code className="font-mono text-[10px]">{activeSpread}</code> ·
                    signal_mode=<code className="font-mono text-[10px]">{activeSignal}</code> ·
                    z_window={calVolDocs.zWin}。
                    {calVolDocs.budgetNote}
                    N_{calVolDocs.near}=−N_{calVolDocs.far}·ν{calVolDocs.far}/ν{calVolDocs.near}（日频，净美元 Vega≈0）。
                    双腿 ATM straddle + 日频期货 delta hedge。绩效自首次开仓次日起算。
                  </p>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wide text-[#000066] mb-0.5">
                    PnL / 希腊分解
                  </div>
                  <p>
                    实际 PnL = 期权 mid 差价 + 期货对冲差价（数据源同上 close）。
                    另有 Black-76 希腊分解面板（见下方 Cumulative Greeks）：
                    ΔPnL≈(m_opt·ΣnΔ + m_fut·n_fut)·dS；
                    Γ≈½ m_opt·ΣnΓ·(dS)²；
                    Vega≈m_opt·Σ n·vega_pt·ΔIV·100；
                    Theta≈m_opt·ΣnΘ·(1/365)；
                    Basis≈m_fut·n_fut·Δ(F−S)；
                    Residual = actual − (Δ+Γ+Vega+Θ+Basis)。
                    实现：<code className="font-mono text-[10px]">backend/engine/calendar_vol_strategy.py</code>。
                  </p>
                </div>
              </div>
            ) : (
              <div className="text-[11px] text-slate-600 leading-relaxed space-y-1.5 border-t border-slate-100 pt-3">
                <p>{data.description}</p>
                {isCallSkew && (
                  <p>
                    {callSkewVegaHedge
                      ? `近月 Long ATM Call / Short ${callSkewDeltaLabel(callSkewOtmDelta)} Call。每日固定开仓之外，用开仓前台账剩余 vega 调整当天手数：ATM(IV)−OTM(IV) 高于过去 252 日中位数时改 ATM 手数，低于中位数时改 OTM 手数。OTM 少卖超过当日新开卖量时允许改为买入。`
                      : `近月 Long ATM Call / Short ${callSkewDeltaLabel(callSkewOtmDelta)} Call，开仓当日 vega 中性，之后不按日再配平。${
                          data.params.iv_spread_filter_enabled
                            ? ` 当前为 IV 过滤版本：开仓日 ATM−OTM ≥ ${String(data.params.iv_spread_max ?? 0)} 时不开新仓；已有持仓仍盯市、到期退出并做日终 Delta 对冲。`
                            : ''
                        }`}
                    每日重叠 vintage；剩余 DTE≤n_roll 平仓。EOD 用最近期货对冲合计 Dollar Δ。
                    Black-76 希腊分解与 Vol RV 台账同口径。
                  </p>
                )}
                {isVolRv && (
                  <p>
                    Book：both=近端卖+远端买；short_only=只做近端卖权+Δ对冲（Carry 默认，可再选 Strangle / Call only / Put only）；
                    long_only=只做远端买权+Δ对冲（Defensive 默认）。λ / Lmin / Lmax 可覆盖。
                    Black-76 希腊分解：ΔPnL≈(m_opt·ΣnΔ + m_fut·n_IF)·dS；
                    Γ≈½ m_opt·ΣnΓ·(dS)²；Vega≈m_opt·Σ n·vega·ΔIV；
                    Theta≈m_opt·ΣnΘ·(1/365)；Basis≈m_fut·Σ n_IF·Δ(F−S)；
                    Residual = actual − (Δ+Γ+Vega+Θ+Basis)。
                  </p>
                )}
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {data.legs.map((l) => (
                <span
                  key={l.id}
                  className={`px-2 py-1 text-[10px] font-bold rounded border ${
                    l.weight > 0
                      ? 'bg-white text-[#000066] border-[#000066]/30'
                      : l.weight < 0
                        ? 'bg-white text-[#D20A10] border-[#D20A10]/30'
                        : 'bg-slate-50 text-slate-700 border-slate-200'
                  }`}
                >
                  {l.product} {l.tenor} · {l.weight > 0 ? '+' : ''}
                  {l.weight} lot
                </span>
              ))}
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-[10px] text-slate-500">
              <div>
                Initial capital: ¥
                {(
                  Number(data.params?.initial_nav ?? data.params?.begin_cash ?? 1e8) / 1e8
                ).toFixed(0)}
                亿
              </div>
              {isTengbo ? (
                <>
                  <div>Mgmt fee: {Number(data.params?.fee_pa ?? 0.01) * 100}% p.a.</div>
                  <div>MMF: {Number(data.params?.mmf_rate ?? 0.02) * 100}% p.a.</div>
                  <div>Take-profit: {Number(data.params?.take_profit_pa ?? 0.06) * 100}% p.a.</div>
                </>
              ) : isVolRvLike ? (
                <>
                  <div>
                    Vol-bump TC: {volRvCostTotals?.useVolBump || data.params?.use_vol_bump_tc ? 'On' : 'Off'}
                    {Number(data.params?.fix_tc ?? 0) > 0
                      ? ` · fix_tc=${Number(data.params?.fix_tc)}pt`
                      : ''}
                  </div>
                  <div>
                    Opt fee/slip:{' '}
                    {((Number(data.params?.option_fee_pct ?? 0) +
                      Number(data.params?.option_slippage_pct ?? 0)) *
                      100).toFixed(2)}
                    %
                  </div>
                  <div>
                    Fut fee/slip:{' '}
                    {((Number(data.params?.futures_fee_pct ?? 0) +
                      Number(data.params?.futures_slippage_pct ?? 0)) *
                      100).toFixed(2)}
                    %
                  </div>
                </>
              ) : (
                <>
                  <div>Slippage: {data.params?.slippage_bp ?? '—'} bp</div>
                  <div>Fee (L/S): {data.params?.fee_pct ?? '—'}%</div>
                  <div>
                    Rebalance: {data.params?.rebalance ?? '—'} · {data.params?.signal_lag ?? '—'}
                  </div>
                </>
              )}
            </div>
          </div>

          <div className="bg-white rounded-lg border border-slate-200 p-4">
            <h3 className="font-bold text-[#000066] text-sm mb-3">净值曲线 (NAV / initial)</h3>
            <ChartZoomFrame
              data={navChart}
              yKeys={
                isCallSkew
                  ? callSkewCompareKeys.length
                    ? ['nav', ...callSkewCompareKeys]
                    : ['nav']
                  : isVolRv
                  ? volRvCompareKeys.length
                    ? ['nav', ...volRvCompareKeys]
                    : ['nav', 'nav_step2', 'nav_step1']
                  : isBasket
                    ? ['nav', 'sos']
                    : isAutocall || isTengbo
                      ? ['nav']
                      : ['nav', 'sos']
              }
              recalcMode="rebase"
              recalcKeys={
                isCallSkew
                  ? callSkewCompareKeys.length
                    ? ['nav', ...callSkewCompareKeys]
                    : ['nav']
                  : isVolRv
                  ? volRvCompareKeys.length
                    ? ['nav', ...volRvCompareKeys]
                    : ['nav', 'nav_step2', 'nav_step1']
                  : isAutocall || isTengbo
                    ? ['nav']
                    : ['nav', 'sos']
              }
              height={340}
            >
              {(win) => (
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={win.data}
                    onClick={(state) => {
                      const label = (state as { activeLabel?: string | number } | undefined)?.activeLabel;
                      if ((isVolRvLike || isHomFamily || isBasket) && label != null) setLedgerChartDate(String(label));
                      if (isAutocall && label != null) setAcInspectDate(String(label));
                    }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                    <YAxis
                      yAxisId="nav"
                      tick={{ fontSize: 10 }}
                      domain={win.yDomain ?? ['auto', 'auto']}
                      allowDataOverflow={!!win.yDomain}
                    />
                    {!isVolRvLike && !isBasket && !isAutocall && !isTengbo && (
                      <YAxis yAxisId="sos" orientation="right" tick={{ fontSize: 9 }} domain={['auto', 'auto']} />
                    )}
                    <Tooltip contentStyle={{ fontSize: 11 }} />
                    <Legend wrapperStyle={{ fontSize: 10 }} />
                    <Line
                      yAxisId="nav"
                      type="monotone"
                      dataKey="nav"
                      name={
                        isCallSkew
                          ? `Call Skew ${callSkewDeltaLabel(callSkewOtmDelta)}${callSkewVegaHedge ? ' 对冲' : ''}${
                              data.params.iv_spread_filter_enabled
                                ? ` IV过滤≥${String(data.params.iv_spread_max ?? 0)}`
                                : ''
                            } NAV`
                          : isVolRv
                          ? volRvCompareKeys.length
                            ? `主 · ${volTilt}/${bookMode}/${effectiveShortStrike}${
                                bookMode === 'short_only' && effectiveShortStrike === 'atm'
                                  ? `/${shortStructure}`
                                  : ''
                              }`
                            : 'Step3 dynamic L'
                          : isBasket
                            ? 'Basket NAV'
                            : isAutocall
                              ? 'Autocall NAV'
                              : isTengbo
                                ? '腾波慧盈 NAV'
                              : 'NAV multiple'
                      }
                      stroke={isVolRvLike ? VOL_RV_CHART.step3 : CHART.nav}
                      dot={false}
                      strokeWidth={2}
                    />
                    {isCallSkew &&
                      callSkewActiveCompare.map((p) => {
                        if (callSkewCompareIsPrimary(p, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn)) return null;
                        if (!callSkewOverlayNav[p.id]?.length) return null;
                        return (
                          <Line
                            key={p.id}
                            yAxisId="nav"
                            type="monotone"
                            dataKey={`cmp_${p.id}`}
                            name={`Call Skew ${p.label}`}
                            stroke={p.color}
                            dot={false}
                            strokeWidth={2}
                            strokeDasharray="6 3"
                            connectNulls
                            isAnimationActive={false}
                          />
                        );
                      })}
                    {isVolRv &&
                      volRvActiveCompare.map((p) => {
                        if (volRvPrimaryMatchesCompare(p, volTilt, bookMode, shortStructure, effectiveShortStrike)) {
                          return null;
                        }
                        if (!volRvOverlayNav[p.id]?.length) return null;
                        return (
                          <Line
                            key={p.id}
                            yAxisId="nav"
                            type="monotone"
                            dataKey={`cmp_${p.id}`}
                            name={p.label}
                            stroke={p.color}
                            dot={false}
                            strokeWidth={2}
                            strokeDasharray={p.dash ?? '6 3'}
                            connectNulls
                            isAnimationActive={false}
                          />
                        );
                      })}
                    {isVolRv && !volRvCompareKeys.length && (
                      <>
                        <Line
                          yAxisId="nav"
                          type="monotone"
                          dataKey="nav_step2"
                          name="Step2 long thr"
                          stroke={VOL_RV_CHART.step2}
                          dot={false}
                          strokeWidth={1.25}
                          strokeDasharray="5 3"
                          connectNulls={false}
                        />
                        <Line
                          yAxisId="nav"
                          type="monotone"
                          dataKey="nav_step1"
                          name="Step1 EOD vanilla"
                          stroke={VOL_RV_CHART.step1}
                          dot={false}
                          strokeWidth={1}
                          strokeDasharray="2 3"
                          connectNulls={false}
                        />
                      </>
                    )}
                    {isBasket && (
                      <Line
                        yAxisId="nav"
                        type="monotone"
                        dataKey="sos"
                        name={data.basket?.equal_weight_label ?? 'Equal-weight'}
                        stroke="#64748B"
                        dot={false}
                        strokeWidth={1.25}
                        strokeDasharray="4 3"
                      />
                    )}
                    {!isVolRvLike && !isBasket && !isAutocall && !isTengbo && (
                      <>
                        <Line yAxisId="sos" type="monotone" dataKey="sos" name={sosLabel} stroke={CHART.spread} dot={false} strokeWidth={1} strokeOpacity={0.55} />
                        <Line yAxisId="sos" type="monotone" dataKey="long_pt" name="Long" stroke={CHART.long} strokeWidth={0} dot={markerDot(CHART.long)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                        <Line yAxisId="sos" type="monotone" dataKey="short_pt" name="Short" stroke={CHART.short} strokeWidth={0} dot={markerDot(CHART.short)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                        <Line yAxisId="sos" type="monotone" dataKey="close_pt" name="Close" stroke={CHART.close} strokeWidth={0} dot={markerDot(CHART.close)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                      </>
                    )}
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartZoomFrame>
            {isVolRv && volRvCompareStatus && (
              <p className="text-[10px] text-slate-500 mt-2 font-mono">{volRvCompareStatus}</p>
            )}
            {isCallSkew && callSkewCompareStatus && (
              <p className="text-[10px] text-slate-500 mt-2 font-mono">{callSkewCompareStatus}</p>
            )}
            <p className="text-[9px] text-slate-400 mt-1">
              {isCallSkew
                ? callSkewCompareKeys.length
                  ? '实线为主曲线净值；虚线为 Compare 叠加（另一档 OTM Δ，或固定开仓 / 对冲开仓）。点击日期打开当日持仓台账。贴边滑条可缩放/平移。'
                  : 'Call Skew 净值（每日 Dollar Δ 对冲）。可选固定开仓或对冲开仓，OTM Δ 可选 20 或 30；Compare 可叠加另一档。点击日期打开当日持仓台账。贴边滑条可缩放/平移。'
                : isVolRv
                ? volRvCompareKeys.length
                  ? '实线为主策略净值；彩色虚线为 Compare 叠加（子策略用各自 Tilt λ/L 缓存；CSVC300C 为 Wind 基准，close÷首日）。与主曲线相同的预设显示为「· 主」。点击日期打开台账。'
                  : '主曲线 Step3（动态杠杆，实线）；Step2 长端阈值虚线；Step1 全量 EOD 对冲虚线。可用上方 Compare 叠加 Balanced / Carry / CSVC300C 等。点击曲线上的日期打开当日持仓台账。贴边滑条可缩放/平移。'
                : isHomFamily
                  ? 'HOM 净值曲线（降频再平衡，无 δ-hedge）。点击日期打开持仓台账；下方为矩诊断图。'
                : isBasket
                  ? '黄线：Basket 净值（目标波动杠杆后）。灰虚线：等权未杠杆参考。权重仅用过去 lookback，无前视。点击日期打开子策略持仓台账。'
                  : '黄线：净值（粗）与 IV spread（细）。点落在 spread 轴上：Long/Normal 红 · Short/Reverse 绿 · 平仓蓝（由 executed position 变化推导）。贴边滑条：横向/纵向缩放与平移。'}
            </p>
          </div>

          {isVolRv && <QisVolRvIvChart history={data?.iv_history} />}

          {isCallSkew && <QisCallSkewIvChart history={data?.iv_history} />}

          {isCallSkew && data?.params?.iv_spread_filter_enabled && data && (
            <QisCallSkewOpenStats
              filtered={data}
              fetchParams={{
                universe: volUniverse,
                target_otm_delta: callSkewFetchDelta,
                long_delta_threshold: longDeltaThr,
                hedger_mode: hedgerMode,
                ...volRvCostParams,
              }}
            />
          )}

          {isVolRv && <QisVolRvPremiumChart history={data?.premium_history} />}

          {isVolRvLike && (
            <QisLedgerPanel
              chartDate={ledgerChartDate}
              params={{
                strategy_id: strategyId,
                universe: volUniverse,
                tilt: volTilt,
                book_mode: bookMode,
                short_structure: shortStructure,
                short_strike_mode: effectiveShortStrike,
                target_otm_delta: callSkewFetchDelta,
                vega_hedge_open: isCallSkew ? callSkewVegaHedge : undefined,
                iv_spread_filter_enabled: callSkewFilterOn ? true : undefined,
                iv_spread_max: callSkewFilterOn ? callSkewIvSpreadMax : undefined,
                long_delta_threshold: longDeltaThr,
                lambda_tilt: lambdaTilt,
                l_min: lMin,
                l_max: lMax,
                hedger_mode: hedgerMode,
                ...volRvCostParams,
              }}
            />
          )}

          {isHomFamily && (
            <QisLedgerPanel
              chartDate={ledgerChartDate}
              params={{
                strategy_id: strategyId,
                universe: homUniverse,
                rebalance: homRebalance,
                preset: homPreset,
                inventory_mode: homInventory,
                deferred_tenor: homTsPreset,
                corridor_preset: homCorridorPreset,
                put_lev_cap: homPutLevCap,
                stress_cap: homStressCap,
                shock_pct: homShockPct,
                min_moneyness: homMinMny,
                max_moneyness: homMaxMny,
                option_fee_pct: optFeePct,
                option_slippage_pct: optSlipPct,
              }}
            />
          )}

          {isBasket && basketBuild.ready && data?.basket && (
            <QisLedgerPanel
              chartDate={ledgerChartDate}
              params={{
                strategy_id: 'qis_basket',
                method: basketBuild.method,
                target_vol: basketBuild.targetVol,
                cvar_alpha: basketBuild.cvarAlpha,
                lookback: basketBuild.lookback,
                rebalance: basketBuild.rebalance,
                specs: basketBuild.specsJson,
              }}
            />
          )}

          {isHomFamily && data?.hom && <HomQisPanel data={data} />}
          {isAutocall && data && (data.citic || data.merqube) && (
            <AutocallableSnowballPanel data={data} strategyType={acStrategyType} />
          )}
          {isAutocall && (
            <AutocallableSnowballInspector
              chartDate={acInspectDate}
              strategyType={acStrategyType}
              params={{
                market: acMarket,
                universe: acUniverse,
                preset: acPreset,
                vol_target: acVolTarget,
                deduction_pa: acDeduction,
                coupon_barrier: acCouponBarrier,
              }}
            />
          )}
          {isTengbo && data?.tengbo && <TengboHuiyingPanel data={data} />}

          {isBasket && data.basket && (
            <>
              <div className="bg-white rounded-lg border border-slate-200 p-4">
                <h3 className="font-bold text-[#000066] text-sm mb-2">最新权重</h3>
                <div className="flex flex-wrap gap-2 mb-3">
                  {(data.basket.members ?? []).map((m, i) => (
                    <span
                      key={m.id}
                      className="px-2 py-1 text-[10px] font-bold rounded border border-slate-200 bg-slate-50 text-[#000066]"
                    >
                      <span
                        className="inline-block w-2 h-2 rounded-full mr-1.5 align-middle"
                        style={{ background: BASKET_COLORS[i % BASKET_COLORS.length] }}
                      />
                      {m.label}: {(m.weight * 100).toFixed(1)}%
                    </span>
                  ))}
                </div>
                {basketWeightChart.length > 0 && basketWeightKeys.length > 0 && (
                  <ChartZoomFrame data={basketWeightChart} yKeys={basketWeightKeys} recalcMode="none" height={260}>
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis tick={{ fontSize: 10 }} domain={['auto', 'auto']} tickFormatter={(v) => `${(Number(v) * 100).toFixed(0)}%`} />
                          <Tooltip
                            contentStyle={{ fontSize: 11 }}
                            formatter={(v: number, name: string) => [
                              `${(Number(v) * 100).toFixed(2)}%`,
                              data.basket?.members.find((m) => m.id === name)?.label ?? name,
                            ]}
                          />
                          <Legend
                            wrapperStyle={{ fontSize: 10 }}
                            formatter={(id) => data.basket?.members.find((m) => m.id === id)?.label ?? id}
                          />
                          {basketWeightKeys.map((k, i) => (
                            <Line
                              key={k}
                              type="monotone"
                              dataKey={k}
                              stroke={seriesColor(i)}
                              strokeDasharray={seriesDash(i)}
                              dot={false}
                              strokeWidth={1.5}
                            />
                          ))}
                        </LineChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                )}
                <p className="text-[9px] text-slate-400 mt-1">
                  杠杆后权重随再平衡更新；Risk Parity = 逆波动，CVaR Risk Parity = 逆历史 CVaR，再缩放到目标波动。
                </p>
              </div>

              {basketComponentChart.length > 0 && (
                <div className="bg-white rounded-lg border border-slate-200 p-4">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">成分净值（再基准）</h3>
                  <ChartZoomFrame
                    data={basketComponentChart}
                    yKeys={basketWeightKeys}
                    recalcMode="rebase"
                    height={280}
                  >
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis
                            tick={{ fontSize: 10 }}
                            domain={win.yDomain ?? ['auto', 'auto']}
                            allowDataOverflow={!!win.yDomain}
                          />
                          <Tooltip contentStyle={{ fontSize: 11 }} />
                          <Legend
                            wrapperStyle={{ fontSize: 10 }}
                            formatter={(id) => data.basket?.members.find((m) => m.id === id)?.label ?? id}
                          />
                          {basketWeightKeys.map((k, i) => (
                            <Line
                              key={k}
                              type="monotone"
                              dataKey={k}
                              name={data.basket?.members.find((m) => m.id === k)?.label ?? k}
                              stroke={seriesColor(i)}
                              strokeDasharray={seriesDash(i)}
                              dot={false}
                              strokeWidth={1.25}
                              connectNulls
                            />
                          ))}
                        </LineChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                </div>
              )}
            </>
          )}

          {isVolRvLike && volRvCumAttrChart.length > 0 && (
            <>
              {volRvCostTotals && (
                <div className="bg-white rounded-lg border border-slate-200 p-4 overflow-x-auto">
                  <h3 className="font-bold text-[#000066] text-sm mb-2">Transaction Cost 分解</h3>
                  <p className="text-[10px] text-slate-500 mb-3">
                    顶部可调：Vol-bump TC=
                    {volRvCostTotals.useVolBump ? 'On' : 'Off'}，fix_tc=
                    {volRvCostTotals.fixTcPts} pt；另叠加 Opt/Fut 比例费。Vol-bump 开启后：买{' '}
                    <span className="font-mono">B76(IV+bump)−level+fix_tc</span>；卖{' '}
                    <span className="font-mono">level−B76(IV−bump)+fix_tc</span>
                    ；bump=max(0.5%, IV×3%)；点数×乘数→CNY。改完点 Refresh 应用。
                  </p>
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-left text-slate-500 border-b border-slate-200">
                        <th className="py-2 pr-3 font-bold">合计 Cost</th>
                        <th className="py-2 pr-3 font-bold">Vol bump</th>
                        <th className="py-2 pr-3 font-bold">Fix TC</th>
                        <th className="py-2 pr-3 font-bold">期权 % fee/slip</th>
                        <th className="py-2 font-bold">期货 fee/slip</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="text-[#000066]">
                        <td className="py-2 pr-3 tabular-nums font-bold">{fmtMoney(volRvCostTotals.total)}</td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: VOL_RV_CHART.costVolBump }}>
                          {fmtMoney(volRvCostTotals.volBump)}
                        </td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: VOL_RV_CHART.costFix }}>
                          {fmtMoney(volRvCostTotals.fixTc)}
                        </td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: VOL_RV_CHART.costPct }}>
                          {fmtMoney(volRvCostTotals.pct)}
                        </td>
                        <td className="py-2 tabular-nums" style={{ color: VOL_RV_CHART.costFut }}>
                          {fmtMoney(volRvCostTotals.futures)}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}

              <div className="bg-white rounded-lg border border-slate-200 p-4">
                <h3 className="font-bold text-[#000066] text-sm mb-3">Cumulative PnL Attribution</h3>
                <ChartZoomFrame
                  data={volRvCumAttrChart}
                  yKeys={['short', 'long', 'fut', 'cost', 'net']}
                  recalcMode="zero"
                  height={320}
                >
                  {(win) => (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={win.data}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                        <YAxis
                          tick={{ fontSize: 10 }}
                          domain={win.yDomain ?? ['auto', 'auto']}
                          allowDataOverflow={!!win.yDomain}
                        />
                        <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => fmtMoney(v)} />
                        <Legend wrapperStyle={{ fontSize: 10 }} />
                        <Line type="monotone" dataKey="short" name="Short opt" stroke={VOL_RV_CHART.short} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="long" name="Long opt" stroke={VOL_RV_CHART.long} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="fut" name="Futures hedge" stroke={VOL_RV_CHART.fut} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="cost" name="−Cost" stroke={VOL_RV_CHART.cost} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="net" name="Net" stroke={VOL_RV_CHART.net} dot={false} strokeWidth={2} />
                      </LineChart>
                    </ResponsiveContainer>
                  )}
                </ChartZoomFrame>
                <p className="text-[9px] text-slate-400 mt-1">
                  累积归因：short/long 期权 MTM + 期货对冲 − 交易成本 = net（恒等校验）。
                </p>
              </div>

              <div className="bg-white rounded-lg border border-slate-200 p-4">
                <h3 className="font-bold text-[#000066] text-sm mb-3">Cumulative Cost 分解</h3>
                <ChartZoomFrame
                  data={volRvCumAttrChart}
                  yKeys={['costVolBump', 'costFix', 'costPct', 'costFutures', 'cost']}
                  recalcMode="zero"
                  height={260}
                >
                  {(win) => (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={win.data}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                        <YAxis
                          tick={{ fontSize: 10 }}
                          domain={win.yDomain ?? ['auto', 'auto']}
                          allowDataOverflow={!!win.yDomain}
                        />
                        <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => fmtMoney(v)} />
                        <Legend wrapperStyle={{ fontSize: 10 }} />
                        <Line type="monotone" dataKey="costVolBump" name="−Vol bump" stroke={VOL_RV_CHART.costVolBump} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="costFix" name="−Fix TC" stroke={VOL_RV_CHART.costFix} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="costPct" name="−Opt % fee" stroke={VOL_RV_CHART.costPct} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="costFutures" name="−Fut fee" stroke={VOL_RV_CHART.costFut} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="cost" name="−Cost total" stroke={VOL_RV_CHART.cost} dot={false} strokeWidth={2} />
                      </LineChart>
                    </ResponsiveContainer>
                  )}
                </ChartZoomFrame>
                <p className="text-[9px] text-slate-400 mt-1">
                  成本分项累积（负号表示从 NAV 扣除）。默认全 0；开启 vol-bump TC 后才有 Vol bump / Fix TC。
                </p>
              </div>

              {volRvDailyAttrChart.length > 0 && (
                <div className="bg-white rounded-lg border border-slate-200 p-4">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">Daily PnL Attribution</h3>
                  <ChartZoomFrame
                    data={volRvDailyAttrChart}
                    yKeys={['short', 'long', 'fut', 'costVolBump', 'costFix', 'costPct', 'costFutures']}
                    recalcMode="none"
                    height={280}
                  >
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis tick={{ fontSize: 10 }} domain={['auto', 'auto']} />
                          <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => fmtMoney(v)} />
                          <Legend wrapperStyle={{ fontSize: 10 }} />
                          <Bar dataKey="short" name="Short opt" stackId="a" fill={VOL_RV_CHART.short} maxBarSize={6} />
                          <Bar dataKey="long" name="Long opt" stackId="a" fill={VOL_RV_CHART.long} maxBarSize={6} />
                          <Bar dataKey="fut" name="Futures hedge" stackId="a" fill={VOL_RV_CHART.fut} maxBarSize={6} />
                          <Bar dataKey="costVolBump" name="−Vol bump" stackId="a" fill={VOL_RV_CHART.costVolBump} maxBarSize={6} />
                          <Bar dataKey="costFix" name="−Fix TC" stackId="a" fill={VOL_RV_CHART.costFix} maxBarSize={6} />
                          <Bar dataKey="costPct" name="−Opt %" stackId="a" fill={VOL_RV_CHART.costPct} maxBarSize={6} />
                          <Bar dataKey="costFutures" name="−Fut fee" stackId="a" fill={VOL_RV_CHART.costFut} maxBarSize={6} />
                        </BarChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                  <p className="text-[9px] text-slate-400 mt-1">
                    日度归因柱：期权/期货 PnL 与成本分项分开堆叠。贴边滑条可缩放/平移。
                  </p>
                </div>
              )}
            </>
          )}

          <div className="bg-white rounded-lg border border-slate-200 p-4 overflow-x-auto">
            <div className="flex flex-wrap items-center gap-2 mb-3">
              <h3 className="font-bold text-[#000066] text-sm">绩效指标</h3>
              {isVolRv && (
                <div className="flex rounded-md border border-slate-200 overflow-hidden">
                  <button
                    type="button"
                    className={segBtnClass(metricsSource === 'primary', false)}
                    onClick={() => setMetricsSource('primary')}
                  >
                    主策略
                  </button>
                  <button
                    type="button"
                    className={segBtnClass(metricsSource === 'csvc300c', !csvcBench?.metrics)}
                    disabled={!csvcBench?.metrics}
                    title={
                      csvcBench?.metrics
                        ? 'Wind CSVC300C.WI（对齐主策略起止日后再算 1y/3y/5y/max）'
                        : csvcMetricsStatus || 'CSVC300C 绩效加载中…'
                    }
                    onClick={() => setMetricsSource('csvc300c')}
                  >
                    CSVC300C
                  </button>
                </div>
              )}
              {isVolRv && metricsSource === 'csvc300c' && csvcBench?.metrics_align_start && (
                <span className="text-[10px] text-slate-400 font-mono">
                  align {csvcBench.metrics_align_start} → {csvcBench.metrics_align_end}
                </span>
              )}
              {isVolRv && csvcMetricsStatus && metricsSource === 'csvc300c' && (
                <span className="text-[10px] text-slate-500 font-mono">{csvcMetricsStatus}</span>
              )}
            </div>
            {(() => {
              const useCsvc = isVolRv && metricsSource === 'csvc300c';
              const metricsMap = (useCsvc ? csvcBench?.metrics : data.metrics) as
                | Record<'1y' | '3y' | '5y' | 'max', QisMetrics>
                | undefined;
              const yearlyRows = (useCsvc ? csvcBench?.yearly_metrics : data.yearly_metrics) ?? [];
              if (!metricsMap) {
                return (
                  <p className="text-[11px] text-slate-400">
                    {useCsvc ? 'CSVC300C 绩效尚未就绪。' : '暂无绩效。'}
                  </p>
                );
              }
              return (
                <>
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-slate-500 border-b border-slate-200">
                  <th className="py-2 pr-3 font-bold">Window</th>
                  <th className="py-2 pr-3 font-bold">Ann. Return</th>
                  <th className="py-2 pr-3 font-bold">Ann. Vol</th>
                  <th className="py-2 pr-3 font-bold">Sharpe</th>
                  <th className="py-2 pr-3 font-bold">MDD</th>
                  <th className="py-2 pr-3 font-bold">MDD / Vol</th>
                  <th className="py-2 pr-3 font-bold">% +Months</th>
                  <th className="py-2 font-bold">Days</th>
                </tr>
              </thead>
              <tbody>
                {WINDOW_LABELS.map(({ key, label }) => {
                  const m = metricsMap[key];
                  if (!m) return null;
                  return (
                    <tr key={key} className="border-b border-slate-100 text-[#000066]">
                      <td className="py-2 pr-3 font-bold">
                        {label}
                        <div className="text-[9px] font-normal text-slate-400 font-mono">
                          {m.start && m.end ? `${m.start} → ${m.end}` : ''}
                        </div>
                      </td>
                      <td className="py-2 pr-3 tabular-nums">{fmtPct(m.ann_return)}</td>
                      <td className="py-2 pr-3 tabular-nums">{fmtPct(m.ann_vol)}</td>
                      <td className="py-2 pr-3 tabular-nums font-bold">{fmtNum(m.sharpe)}</td>
                      <td className="py-2 pr-3 tabular-nums">{fmtPct(m.mdd)}</td>
                      <td className="py-2 pr-3 tabular-nums">{fmtNum(m.mdd_vol)}</td>
                      <td className="py-2 pr-3 tabular-nums">
                        {m.pct_positive_months == null ? '—' : `${m.pct_positive_months.toFixed(1)}%`}
                      </td>
                      <td className="py-2 tabular-nums text-slate-500">{m.n_days}</td>
                    </tr>
                  );
                })}
                {yearlyRows.length > 0 && (
                  <tr className="border-b border-slate-200">
                    <td colSpan={8} className="pt-3 pb-1 text-[10px] font-bold uppercase tracking-wide text-slate-500">
                      Calendar year
                    </td>
                  </tr>
                )}
                {yearlyRows.map((m) => (
                  <tr key={`y-${m.year}`} className="border-b border-slate-100 text-[#000066]">
                    <td className="py-2 pr-3 font-bold">
                      {m.year}
                      <div className="text-[9px] font-normal text-slate-400 font-mono">
                        {m.start && m.end ? `${m.start} → ${m.end}` : ''}
                      </div>
                    </td>
                    <td className="py-2 pr-3 tabular-nums">{fmtPct(m.ann_return)}</td>
                    <td className="py-2 pr-3 tabular-nums">{fmtPct(m.ann_vol)}</td>
                    <td className="py-2 pr-3 tabular-nums font-bold">{fmtNum(m.sharpe)}</td>
                    <td className="py-2 pr-3 tabular-nums">{fmtPct(m.mdd)}</td>
                    <td className="py-2 pr-3 tabular-nums">{fmtNum(m.mdd_vol)}</td>
                    <td className="py-2 pr-3 tabular-nums">
                      {m.pct_positive_months == null ? '—' : `${m.pct_positive_months.toFixed(1)}%`}
                    </td>
                    <td className="py-2 tabular-nums text-slate-500">{m.n_days}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-[9px] text-slate-400 mt-2">
              Sharpe 以 rf=0、252 交易日年化；MDD 为净值最大回撤。Calendar year
              按自然年切分，年初净值再基准化为 1；首尾不完整年份同样按实际交易日年化。
              {useCsvc
                ? ' CSVC300C 与主策略共用同一套公式，并按主策略 summary 起止日对齐后再算窗口。'
                : ''}
            </p>
                </>
              );
            })()}
            {isCallSkew && callSkewCompareKeys.length > 0 && (
              <div className="mt-3 overflow-x-auto">
                <div className="text-[10px] font-bold uppercase tracking-wide text-slate-500 mb-1">
                  Compare 绩效（Since inception）
                </div>
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-left text-slate-500 border-b border-slate-200">
                      <th className="py-1.5 pr-3 font-bold">曲线</th>
                      <th className="py-1.5 pr-3 font-bold">Ann. Return</th>
                      <th className="py-1.5 pr-3 font-bold">Sharpe</th>
                      <th className="py-1.5 pr-3 font-bold">MDD</th>
                      <th className="py-1.5 font-bold">Days</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr className="border-b border-slate-100 text-[#000066]">
                      <td className="py-1.5 pr-3 font-bold">主曲线</td>
                      <td className="py-1.5 pr-3 tabular-nums">{fmtPct(data.metrics?.max?.ann_return)}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{fmtNum(data.metrics?.max?.sharpe)}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{fmtPct(data.metrics?.max?.mdd)}</td>
                      <td className="py-1.5 tabular-nums">{data.metrics?.max?.n_days ?? '—'}</td>
                    </tr>
                    {callSkewActiveCompare
                      .filter((p) => !callSkewCompareIsPrimary(p, callSkewOtmDelta, callSkewVegaHedge, callSkewFilterOn))
                      .map((p) => {
                        const m = callSkewOverlayMetrics[p.id]?.max;
                        return (
                          <tr key={`m-${p.id}`} className="border-b border-slate-100 text-[#000066]">
                            <td className="py-1.5 pr-3 font-bold">{p.label}</td>
                            <td className="py-1.5 pr-3 tabular-nums">{m ? fmtPct(m.ann_return) : '—'}</td>
                            <td className="py-1.5 pr-3 tabular-nums">{m ? fmtNum(m.sharpe) : '—'}</td>
                            <td className="py-1.5 pr-3 tabular-nums">{m ? fmtPct(m.mdd) : '—'}</td>
                            <td className="py-1.5 tabular-nums">{m?.n_days ?? '—'}</td>
                          </tr>
                        );
                      })}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {data.pnl_decomposition && decompChart.length > 0 && (
            <>
              <div className="bg-white rounded-lg border border-slate-200 p-4">
                <h3 className="font-bold text-[#000066] text-sm mb-3">Cumulative Greeks & Basis PnL</h3>
                <ChartZoomFrame
                  data={decompChart}
                  yKeys={['vega', 'theta', 'gamma', 'basis', 'net_delta', 'residual']}
                  recalcMode="zero"
                  height={320}
                >
                  {(win) => (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={win.data}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                        <YAxis
                          tick={{ fontSize: 10 }}
                          domain={win.yDomain ?? ['auto', 'auto']}
                          allowDataOverflow={!!win.yDomain}
                        />
                        <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => fmtMoney(v)} />
                        <Legend wrapperStyle={{ fontSize: 10 }} />
                        <Line type="monotone" dataKey="vega" name="Vega" stroke={DECOMP_COLORS.vega} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="theta" name="Theta" stroke={DECOMP_COLORS.theta} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="gamma" name="Gamma" stroke={DECOMP_COLORS.gamma} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="basis" name="Basis" stroke={DECOMP_COLORS.basis} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="net_delta" name="Net Delta" stroke={DECOMP_COLORS.net_delta} dot={false} strokeWidth={1.5} />
                        <Line type="monotone" dataKey="residual" name="Residual" stroke={DECOMP_COLORS.residual} dot={false} strokeWidth={1} strokeDasharray="4 3" />
                      </LineChart>
                    </ResponsiveContainer>
                  )}
                </ChartZoomFrame>
                <p className="text-[9px] text-slate-400 mt-1">
                  累积曲线对应上方口径中的 Black-76 分解；账面 NAV 仍以 mid MTM + 期货对冲为准，Residual 吸收模型与 MTM 之差。
                </p>
              </div>

              {dailyGreeksChart.length > 0 && (
                <div className="bg-white rounded-lg border border-slate-200 p-4">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">Daily Greeks PnL</h3>
                  <ChartZoomFrame
                    data={dailyGreeksChart}
                    yKeys={['vega', 'gamma', 'theta']}
                    recalcMode="none"
                    height={280}
                  >
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis
                            yAxisId="vega"
                            tick={{ fontSize: 10 }}
                            domain={['auto', 'auto']}
                            stroke={DECOMP_COLORS.vega}
                          />
                          <YAxis
                            yAxisId="gt"
                            orientation="right"
                            tick={{ fontSize: 10 }}
                            domain={['auto', 'auto']}
                            stroke={DECOMP_COLORS.gamma}
                          />
                          <Tooltip contentStyle={{ fontSize: 11 }} formatter={(v: number) => fmtMoney(v)} />
                          <Legend wrapperStyle={{ fontSize: 10 }} />
                          <Bar yAxisId="vega" dataKey="vega" name="Vega (左轴)" fill={DECOMP_COLORS.vega} maxBarSize={6} />
                          <Bar yAxisId="gt" dataKey="gamma" name="Gamma (右轴)" fill={DECOMP_COLORS.gamma} maxBarSize={6} />
                          <Bar yAxisId="gt" dataKey="theta" name="Theta (右轴)" fill={DECOMP_COLORS.theta} maxBarSize={6} />
                        </BarChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                  <p className="text-[9px] text-slate-400 mt-1">
                    日度（非累积）分解：Vega 用左轴；Gamma / Theta 用右轴（量级通常更小）。贴边滑条可缩放/平移。
                  </p>
                </div>
              )}

              {data.pnl_contribution && (
                <div className="bg-white rounded-lg border border-slate-200 p-4 overflow-x-auto">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">PnL Risk Contribution</h3>
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-left text-slate-500 border-b border-slate-200">
                        <th className="py-2 pr-3 font-bold">Total PnL (¥)</th>
                        <th className="py-2 pr-3 font-bold">Vega %</th>
                        <th className="py-2 pr-3 font-bold">Theta Carry %</th>
                        <th className="py-2 pr-3 font-bold">Gamma Drag %</th>
                        <th className="py-2 pr-3 font-bold">Basis Impact %</th>
                        <th className="py-2 pr-3 font-bold">Net Delta %</th>
                        <th className="py-2 font-bold">Residual %</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="text-[#000066]">
                        <td className="py-2 pr-3 tabular-nums font-bold">{fmtMoney(data.pnl_contribution.total_pnl)}</td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: DECOMP_COLORS.vega }}>
                          {data.pnl_contribution.vega_pct == null ? '—' : `${data.pnl_contribution.vega_pct.toFixed(1)}%`}
                        </td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: DECOMP_COLORS.theta }}>
                          {data.pnl_contribution.theta_pct == null ? '—' : `${data.pnl_contribution.theta_pct.toFixed(1)}%`}
                        </td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: DECOMP_COLORS.gamma }}>
                          {data.pnl_contribution.gamma_pct == null ? '—' : `${data.pnl_contribution.gamma_pct.toFixed(1)}%`}
                        </td>
                        <td className="py-2 pr-3 tabular-nums" style={{ color: DECOMP_COLORS.basis }}>
                          {data.pnl_contribution.basis_pct == null ? '—' : `${data.pnl_contribution.basis_pct.toFixed(1)}%`}
                        </td>
                        <td className="py-2 pr-3 tabular-nums">
                          {data.pnl_contribution.net_delta_pct == null ? '—' : `${data.pnl_contribution.net_delta_pct.toFixed(1)}%`}
                        </td>
                        <td className="py-2 tabular-nums text-slate-500">
                          {data.pnl_contribution.residual_pct == null ? '—' : `${data.pnl_contribution.residual_pct.toFixed(1)}%`}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}

              {showGarchSignalChart && garchChartData.length > 0 && (
                <div className="bg-white rounded-lg border border-slate-200 p-4">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">
                    {tenorLabel} GARCH-z &{' '}
                    {isRegimeSignalMode(activeSignal)
                      ? 'Decision Shock Bands'
                      : isRegime2SignalMode(activeSignal)
                        ? 'Stress Gate (10/90)'
                        : 'Rolling Quantile Bands'}
                  </h3>
                  <ChartZoomFrame
                    data={garchChartData}
                    yKeys={
                      isRegimeSignalMode(activeSignal)
                        ? [...regimeShockYKeys]
                        : isRegime2SignalMode(activeSignal)
                          ? ['spread_pts', 'enter_hi', 'enter_lo']
                          : ['spread_pts', 'enter_hi', 'enter_lo', 'exit_hi', 'exit_lo']
                    }
                    recalcMode="none"
                    height={300}
                  >
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis
                            tick={{ fontSize: 10 }}
                            domain={win.yDomain ?? ['auto', 'auto']}
                            allowDataOverflow={!!win.yDomain}
                          />
                          <Tooltip contentStyle={{ fontSize: 11 }} />
                          <Legend wrapperStyle={{ fontSize: 10 }} />
                          <Line type="monotone" dataKey="spread_pts" name="garch_z" stroke={CHART.spread} dot={false} strokeWidth={1.5} />
                          {isRegimeSignalMode(activeSignal) ? (
                            <>
                              <Line type="monotone" dataKey="q90" name="shk q90 (ext)" stroke={CHART.shockExt} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              <Line type="monotone" dataKey="q10" name="shk q10 (ext)" stroke={CHART.shockExt} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              {regimeShowFade && (
                                <>
                                  <Line type="monotone" dataKey="q80" name="shk q80 (calm)" stroke={CHART.shockCalm} dot={false} strokeWidth={1} strokeDasharray="2 4" connectNulls />
                                  <Line type="monotone" dataKey="q20" name="shk q20 (calm)" stroke={CHART.shockCalm} dot={false} strokeWidth={1} strokeDasharray="2 4" connectNulls />
                                </>
                              )}
                            </>
                          ) : (
                            <>
                              <Line type="monotone" dataKey="enter_hi" name={`Enter hi (${enterPct.split('/')[1]}%)`} stroke={CHART.enterBand} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              <Line type="monotone" dataKey="enter_lo" name={`Enter lo (${enterPct.split('/')[0]}%)`} stroke={CHART.enterBand} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              {!isRegime2SignalMode(activeSignal) && (
                                <>
                                  <Line type="monotone" dataKey="exit_hi" name="Exit hi" stroke={CHART.exitBand} dot={false} strokeWidth={1} strokeDasharray="2 4" connectNulls />
                                  <Line type="monotone" dataKey="exit_lo" name="Exit lo" stroke={CHART.exitBand} dot={false} strokeWidth={1} strokeDasharray="2 4" connectNulls />
                                </>
                              )}
                            </>
                          )}
                          <Line type="monotone" dataKey="long_pt" name="Long" stroke={CHART.long} strokeWidth={0} dot={markerDot(CHART.long)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                          <Line type="monotone" dataKey="short_pt" name="Short" stroke={CHART.short} strokeWidth={0} dot={markerDot(CHART.short)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                          <Line type="monotone" dataKey="close_pt" name="Close" stroke={CHART.close} strokeWidth={0} dot={markerDot(CHART.close)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                        </LineChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                  <p className="text-[9px] text-slate-400 mt-1">
                    {isRegimeSignalMode(activeSignal)
                      ? '黄线：garch_z。紫虚线：冲击极端 shk q10/q90（Mom 加速入场 / Mom 不利冲击出场 / Fade crisis）。青虚线：冷静带 shk q20/q80（Fade 双日冷静入场）。分位 = 过去 W 日、shift(1)，与 FSM 决策同一套。'
                      : isRegime2SignalMode(activeSignal)
                        ? '黄线：garch_z。紫虚线：压力门 10/90（连续 N 日越出 → 停新开）。平仓不看这张图，看下方 Spread 回到 q50。'
                        : `黄线：garch_z。紫/灰虚线：对 garch_z 的滚动分位带（${enterPct} 入场 · ${exitPct} 出场口径）。`}
                    {' '}散点为实际成交：Long 红 · Short 绿 · 平仓蓝
                    {isRegimeSignalMode(activeSignal) || isRegime2SignalMode(activeSignal)
                      ? '（标在成交日 garch_z 水平）。'
                      : '。'}
                  </p>
                </div>
              )}

              {showSpreadBandChart && spreadChartData.length > 0 && (
                <div className="bg-white rounded-lg border border-slate-200 p-4">
                  <h3 className="font-bold text-[#000066] text-sm mb-3">
                    {isRegimeSignalMode(activeSignal)
                      ? `${tenorLabel} Spread & Decision Level Bands`
                      : activeSignal === 'garch_z'
                        ? `${tenorLabel} CT-IV Spread`
                        : `${tenorLabel} Spread & Rolling Quantile Bands`}
                  </h3>
                  <ChartZoomFrame
                    data={spreadChartData}
                    yKeys={
                      isRegimeSignalMode(activeSignal)
                        ? [...regimeLevelYKeys]
                        : activeSignal === 'garch_z'
                          ? ['spread_pts']
                          : ['spread_pts', 'enter_hi', 'enter_lo', 'q50']
                    }
                    recalcMode="none"
                    height={300}
                  >
                    {(win) => (
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={win.data}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 9 }} minTickGap={40} />
                          <YAxis
                            tick={{ fontSize: 10 }}
                            domain={win.yDomain ?? ['auto', 'auto']}
                            allowDataOverflow={!!win.yDomain}
                            unit="pt"
                          />
                          <Tooltip contentStyle={{ fontSize: 11 }} />
                          <Legend wrapperStyle={{ fontSize: 10 }} />
                          <Line
                            type="monotone"
                            dataKey="spread_pts"
                            name={ivSpreadLabel}
                            stroke={CHART.spread}
                            dot={false}
                            strokeWidth={1.5}
                          />
                          {isRegimeSignalMode(activeSignal) ? (
                            <>
                              <Line type="monotone" dataKey="q90" name="lvl q90" stroke={CHART.fadeExt} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              <Line type="monotone" dataKey="q10" name="lvl q10" stroke={CHART.fadeExt} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              {regimeShowMom && (
                                <>
                                  <Line type="monotone" dataKey="q75" name="lvl q75 (Mom)" stroke={CHART.accel} dot={false} strokeWidth={1} strokeDasharray="2 3" connectNulls />
                                  <Line type="monotone" dataKey="q25" name="lvl q25 (Mom)" stroke={CHART.accel} dot={false} strokeWidth={1} strokeDasharray="2 3" connectNulls />
                                </>
                              )}
                              <Line type="monotone" dataKey="q50" name="lvl q50 (mean)" stroke={CHART.meanRev} dot={false} strokeWidth={1.25} strokeDasharray="1 3" connectNulls />
                            </>
                          ) : activeSignal === 'quantile' || isRegime2SignalMode(activeSignal) ? (
                            <>
                              <Line type="monotone" dataKey="enter_hi" name={`Enter hi (${enterPct.split('/')[1]}%)`} stroke={CHART.enterBand} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              <Line type="monotone" dataKey="enter_lo" name={`Enter lo (${enterPct.split('/')[0]}%)`} stroke={CHART.enterBand} dot={false} strokeWidth={1} strokeDasharray="4 3" connectNulls />
                              <Line type="monotone" dataKey="q50" name="Exit q50" stroke={CHART.meanRev} dot={false} strokeWidth={1.25} strokeDasharray="1 3" connectNulls />
                            </>
                          ) : null}
                          <Line type="monotone" dataKey="long_pt" name="Long" stroke={CHART.long} strokeWidth={0} dot={markerDot(CHART.long)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                          <Line type="monotone" dataKey="short_pt" name="Short" stroke={CHART.short} strokeWidth={0} dot={markerDot(CHART.short)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                          <Line type="monotone" dataKey="close_pt" name="Close" stroke={CHART.close} strokeWidth={0} dot={markerDot(CHART.close)} activeDot={false} legendType="circle" connectNulls={false} isAnimationActive={false} />
                        </LineChart>
                      </ResponsiveContainer>
                    )}
                  </ChartZoomFrame>
                  <p className="text-[9px] text-slate-400 mt-1">
                    {isRegimeSignalMode(activeSignal)
                      ? '黄线：CT-IV Spread。紫：共享极端/外沿 lvl q10/q90；青：Momentum 内沿 lvl q25/q75；褐：均值 lvl q50（Fade 出场 + Mom 衰竭）。分位与决策同一套（过去 W 日、shift(1)）。散点：Long 红 · Short 绿 · 平仓蓝。'
                      : activeSignal === 'garch_z'
                        ? '黄线：CT-IV Spread（vol pts）。本图不叠分位带——开平仓由上方 GARCH-z 决策分位决定。散点标在成交日 Spread 水平。'
                        : isRegime2SignalMode(activeSignal)
                          ? `黄线：CT-IV Spread（vol pts）。紫虚线：入场分位 ${enterPct}；褐线：q50，多头落到这条线及以下、空头落到这条线及以上即平。上方 GARCH-z 图只是压力门。散点：Long 红 · Short 绿 · 平仓蓝。`
                          : `黄线：CT-IV Spread（vol pts）。紫虚线：入场分位 ${enterPct}；褐线：q50 平仓。散点：Long 红 · Short 绿 · 平仓蓝。分位仅用过去 ${data.signal.window ?? data.params.z_window ?? 252} 日、不含当日/未来。Reverse 最长 20 交易日。`}
                  </p>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
};

export default QisView;
