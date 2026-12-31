import {
  FetchRetryOpts,
  _asRetryOpts,
  getJson,
  getJsonWithRetry,
  postJson,
  postJsonWithRetry,
} from './http';

export interface QisStrategyInfo {
  id: string;
  name: string;
  status?: string;
  blurb?: string;
  family?: string;
  universe?: string;
}

export interface QisMetrics {
  n_days: number;
  ann_return: number | null;
  ann_vol: number | null;
  sharpe: number | null;
  mdd: number | null;
  mdd_vol: number | null;
  pct_positive_months: number | null;
  start?: string | null;
  end?: string | null;
  /** Present on yearly_metrics rows only. */
  year?: number;
}

export interface QisPnLDecomposition {
  dates: string[];
  vega_pnl: number[];
  theta_pnl: number[];
  gamma_pnl: number[];
  basis_pnl: number[];
  net_delta_pnl: number[];
  residual_pnl: number[];
}

/** Daily (non-cumulative) greek PnL for bar charts. */
export interface QisDailyGreeks {
  dates: string[];
  vega_pnl: number[];
  theta_pnl: number[];
  gamma_pnl: number[];
}

export type QisTenorPair = '3M-6M' | '1M-3M';
export type QisSideMode = 'both' | 'long_only' | 'short_only';
export type QisSpreadMode = 'iv' | 'iv2';
export type QisSignalMode =
  | 'quantile'
  | 'garch_z'
  | 'regime'
  | 'regime_momentum'
  | 'regime_fade'
  | 'regime2';
export type QisVolRvTilt = 'balanced' | 'carry' | 'defensive';
export type QisVolRvBookMode = 'both' | 'short_only' | 'long_only';
export type QisVolRvShortStructure = 'strangle' | 'call' | 'put';
/** atm = legacy ATM short; otm4 = four OTM calls at δ=0.2/0.25/0.3/0.35 with equal N/4. */
export type QisVolRvShortStrikeMode = 'atm' | 'otm4';
export type QisVolRvUniverse =
  | '300'
  | '50'
  | '1000'
  | 'AU'
  | 'SC'
  | 'GC'
  | 'CL'
  | 'ES'
  | 'CU'
  | 'M'
  | 'I'
  | 'RB'
  | 'HC'
  | 'J'
  | 'JM'
  | 'NQ'
  | 'TU'
  | 'FV'
  | 'TY'
  | 'LCO';
export const CALL_SKEW_STRATEGY_ID = 'qis_call_skew';
/** Dashboard default short-call |delta|. Engine/API fallback stays 0.30 when the query is omitted. */
export const CALL_SKEW_TARGET_OTM_DELTA = 0.2;
export const CALL_SKEW_OTM_DELTAS = [0.2, 0.3] as const;

export function isCallSkewStrategyId(id: string | null | undefined): boolean {
  return String(id || '') === CALL_SKEW_STRATEGY_ID;
}

export function isVolRvStyleStrategyId(id: string | null | undefined): boolean {
  const sid = String(id || '');
  return sid === 'csi300_vol_rv' || sid === 'csi300_vol_rv_otm4' || sid === CALL_SKEW_STRATEGY_ID;
}

export const VOL_RV_STYLE_PRESETS: Record<
  QisVolRvTilt,
  { lambda_tilt: number; l_min: number; l_max: number; book_mode: QisVolRvBookMode }
> = {
  balanced: { lambda_tilt: 1.0, l_min: 0.5, l_max: 2.5, book_mode: 'both' },
  carry: { lambda_tilt: 0.5, l_min: 0.25, l_max: 1.25, book_mode: 'short_only' },
  defensive: { lambda_tilt: 1.8, l_min: 1.0, l_max: 4.0, book_mode: 'long_only' },
};
/** Standalone OTM4 Calls Balanced book (tighter L than ATM Balanced). */
export const VOL_RV_OTM4_BALANCED_LEVERAGE = {
  lambda_tilt: 0.3,
  l_min: 0.1,
  l_max: 0.4,
} as const;
export type QisHomUniverse = '300' | '50' | '1000' | 'AU' | 'SC';
export type QisHomStrategyId =
  | 'qis_long_skew'
  | 'qis_short_kurtosis'
  | 'qis_kurt_corr_var_rv'
  | 'qis_kurt_term_structure';
export type QisHomRebalance = 'daily' | 'weekly' | 'biweekly' | 'monthly';
export type QisHomKurtPreset = 'S1' | 'S2' | 'S3';
export type QisHomCorridorPreset = 'sym' | 'down';
export type QisHomInventoryMode = 'overlapping' | 'periodic' | 'ladder';
export type QisHedgerMode = 'eod_close' | 'intraday_curve';
export type QisBasketMethod = 'vol_rp' | 'cvar_rp';
export type QisBasketSignal = 'quantile' | 'garch_z' | 'regime2';

export const HOM_STRATEGY_IDS: QisHomStrategyId[] = [
  'qis_long_skew',
  'qis_short_kurtosis',
  'qis_kurt_corr_var_rv',
  'qis_kurt_term_structure',
];

export function isHomStrategyId(id: string | null | undefined): id is QisHomStrategyId {
  return !!id && (HOM_STRATEGY_IDS as string[]).includes(id);
}

export interface QisCarryParams {
  /** Open a new vintage every N sessions (1 = daily). */
  open_every_n?: number;
  /** Exit this many sessions before the short-month expiry. */
  n_roll?: number;
  /** Gross point notional per vintage as a fraction of NAV. */
  daily_budget_frac?: number;
  /** Skip a short month with fewer calendar days to expiry. */
  short_min_dte?: number;
}

export interface QisBasketParams {
  method?: QisBasketMethod | string;
  target_vol?: number;
  cvar_alpha?: number;
  lookback?: number;
  rebalance?: number;
  universe?: '50' | '300' | '1000' | string;
  signals?: QisBasketSignal[] | string[];
  /** Explicit member ids: cal:… / vrv:… / carry:cross:na */
  members?: string;
  /** JSON list of {id, params} sub-strategy specs. */
  specs?: string;
  tenor_pair?: QisTenorPair | string;
  side_mode?: QisSideMode | string;
  spread_mode?: QisSpreadMode | string;
}

export interface QisBasketBlock {
  method: string;
  target_vol: number;
  cvar_alpha: number;
  lookback: number;
  rebalance_days: number;
  members: { id: string; label: string; weight: number }[];
  weights: Record<string, number | string>[];
  rebalance_log?: Record<string, number | string>[];
  components?: { id: string; label: string; nav: { d: string; nav: number }[] }[];
  equal_weight_label?: string;
}

export interface QisNavPoint {
  d: string;
  nav: number;
  sos?: number | null;
}

export interface QisVolRvAblation {
  step1_eod_vanilla: QisNavPoint[];
  step2_long_threshold: QisNavPoint[];
  step3_dynamic_leverage: QisNavPoint[];
}

export interface QisVolRvAttribution {
  dates: string[];
  short_option_pnl: number[];
  long_option_pnl: number[];
  futures_hedge_pnl: number[];
  transaction_cost: number[];
  /** Option vol-bump half-spread TC (CNY ≥ 0). */
  cost_option_vol_bump?: number[];
  /** Option fixed TC points × multiplier (CNY ≥ 0). */
  cost_option_fix_tc?: number[];
  /** Option fee+slippage % of notional (CNY ≥ 0). */
  cost_option_pct?: number[];
  /** Futures hedge fee+slippage (CNY ≥ 0). */
  cost_futures?: number[];
  net_pnl: number[];
}

export interface QisVolRvGreeksSummary {
  dates: string[];
  /** Cash-point hedge residual Σ n·δ·m_opt + N_fut·m_fut (≈0 after flat hedge). */
  net_hedge_pt_delta?: number[];
  /** Band-retained residual in the same units (long threshold). */
  unhedged_band_pt_delta?: number[];
  /** Basis risk (API key net_delta): cash +1% S/F exposure — options use S, futures use F. */
  net_delta: number[];
  /** cash_gamma_1pct_delta = Σ n·γ·m·F²·0.01 */
  net_gamma: number[];
  net_vega: number[];
  net_theta: number[];
  long_dynamic_leverage: (number | null)[];
}

export interface QisVolRvParams {
  universe?: QisVolRvUniverse | string;
  tilt?: QisVolRvTilt | string;
  book_mode?: QisVolRvBookMode | string;
  short_structure?: QisVolRvShortStructure | string;
  short_strike_mode?: QisVolRvShortStrikeMode | string;
  target_otm_delta?: number;
  long_delta_threshold?: number;
  lambda_tilt?: number;
  l_min?: number;
  l_max?: number;
  hedger_mode?: QisHedgerMode | string;
  option_fee_pct?: number;
  option_slippage_pct?: number;
  futures_fee_pct?: number;
  futures_slippage_pct?: number;
  /** Quote points; default 0 (VST-167). */
  fix_tc?: number;
  /** B76(IV±bump) TC; default false (VST-167). */
  use_vol_bump_tc?: boolean;
  /** Call Skew: tilt the daily open to offset live-book cash vega. */
  vega_hedge_open?: boolean;
  /** Call Skew fixed mode: skip open when ATM−OTM IV ≥ iv_spread_max. */
  iv_spread_filter_enabled?: boolean;
  /** Absolute IV difference; default 0. */
  iv_spread_max?: number;
  /** Stats only: ask the API to attach per-day open flags. Default backtest omits this. */
  include_call_skew_open_daily?: boolean;
  ablation?: boolean;
}

export interface QisHomParams {
  universe?: QisHomUniverse | string;
  rebalance?: QisHomRebalance | string;
  preset?: string;
  inventory_mode?: QisHomInventoryMode | string;
  deferred_tenor?: '2M' | '3M' | string;
  n_roll?: number;
  dte_min?: number;
  dte_max?: number;
  min_moneyness?: number;
  max_moneyness?: number;
  depth_mode?: 'moneyness' | 'sigma' | string;
  sigma_k?: number;
  put_lev_cap?: number;
  stress_cap?: number;
  shock_pct?: number;
  corridor_preset?: QisHomCorridorPreset | string;
  option_fee_pct?: number;
  option_slippage_pct?: number;
}

export interface QisHomDiagnostics {
  implied_vs_realized?: {
    d: string;
    implied?: number | null;
    realized?: number | null;
    spread_cum?: number | null;
    role?: string;
  }[];
  replication_scatter?: {
    points: { d: string; theo: number; actual: number; role?: string; cum_spread?: number }[];
    alpha?: number | null;
    beta?: number | null;
    r2?: number | null;
  };
  strip_weights?: {
    strike: number;
    cp: string;
    n: number;
    moneyness?: number;
    mid?: number;
  }[];
  risk_utilization?: {
    d: string;
    put_leverage?: number;
    stress_loss?: number;
    put_cap?: number;
    stress_cap?: number;
    scale?: number;
  }[];
  scaling_events?: { d: string; scale?: number; raw_leverage?: number; raw_stress?: number; role?: string }[];
}

/** True for any Regime v2 book (both / momentum-only / fade-only). */
export function isRegimeSignalMode(mode: string | null | undefined): boolean {
  return (
    mode === 'regime' || mode === 'regime_momentum' || mode === 'regime_fade'
  );
}

/** Quantile base + dual-day garch_z stress gate. */
export function isRegime2SignalMode(mode: string | null | undefined): boolean {
  return mode === 'regime2';
}

export interface QisTradeMarker {
  d: string;
  kind: 'long' | 'short' | 'close' | string;
  spread?: number | null;
  sos?: number | null;
  /** CT-IV spread level (for IV reference chart under garch_z / regime). */
  spread_iv?: number | null;
  sos_iv?: number | null;
  /** garch_z at trade date (for GARCH-z chart markers under regime). */
  garch_z?: number | null;
  position?: number;
  prev_position?: number;
  regime_mode?: string | null;
}

export interface QisSignalSeries {
  dates: string[];
  /** Decision level: raw CT-IV spread or garch_z (see signal_mode / level_scale). */
  spread: number[];
  spread_iv?: (number | null)[];
  /** Expanding GARCH-z (regime / garch_z modes). */
  garch_z?: (number | null)[];
  zscore: (number | null)[];
  position: number[];
  signal_next?: number[];
  /** Executed position transitions (presentation); fallback: derive from position[] */
  trade_markers?: QisTradeMarker[];
  /** @deprecated fixed Z bands — prefer enter_hi/lo time series */
  enter_band?: number;
  exit_band?: number;
  enter_hi?: (number | null)[];
  enter_lo?: (number | null)[];
  exit_hi?: (number | null)[];
  exit_lo?: (number | null)[];
  /** Prior-window median. Quantile and regime2 exit when spread returns to this level. */
  q50?: (number | null)[];
  /** CT-IV spread rolling bands (reference; equals enter_* when signal_mode=quantile). */
  iv_enter_hi?: (number | null)[];
  iv_enter_lo?: (number | null)[];
  iv_exit_hi?: (number | null)[];
  iv_exit_lo?: (number | null)[];
  /** Rolling 10/90·40/60 bands on garch_z (legacy chart fields; regime UI uses shk_*). */
  gz_enter_hi?: (number | null)[];
  gz_enter_lo?: (number | null)[];
  gz_exit_hi?: (number | null)[];
  gz_exit_lo?: (number | null)[];
  /** Regime decision level (Spread) quantiles — prior W days, shift(1). */
  lvl_q01?: (number | null)[];
  lvl_q10?: (number | null)[];
  lvl_q25?: (number | null)[];
  lvl_q50?: (number | null)[];
  lvl_q75?: (number | null)[];
  lvl_q90?: (number | null)[];
  lvl_q99?: (number | null)[];
  /** Regime decision shock (garch_z) quantiles. */
  shk_q10?: (number | null)[];
  shk_q20?: (number | null)[];
  shk_q25?: (number | null)[];
  shk_q75?: (number | null)[];
  shk_q80?: (number | null)[];
  shk_q90?: (number | null)[];
  enter_q?: number;
  exit_lo_q?: number;
  exit_hi_q?: number;
  window?: number;
  signal_mode?: QisSignalMode | string;
  /** Multiply spread/bands for chart: 100 = vol pts, 1 = garch_z units. */
  level_scale?: number;
  perf_start?: string;
  first_open?: string;
}

export interface QisPnLContribution {
  total_pnl: number;
  vega_pct: number | null;
  theta_pct: number | null;
  gamma_pct: number | null;
  basis_pct: number | null;
  net_delta_pct: number | null;
  residual_pct: number | null;
}

export type QisAutocallStrategyType = 'citic' | 'merqube_caie';
export type QisAutocallMarket = 'CN' | 'US';
export type QisAutocallUniverse = 'CN-300' | 'CN-500' | 'US-ES' | 'US-NQ' | string;

export interface QisAutocallParams {
  strategy_type?: QisAutocallStrategyType;
  market?: QisAutocallMarket | string;
  universe?: QisAutocallUniverse;
  start?: string;
  end?: string;
  refresh?: boolean;
  preset?: number;
  compare_presets?: boolean;
  max_weight?: number;
  lock_threshold?: number;
  upper_cap?: number;
  lower_floor?: number;
  vol_target?: number;
  max_exposure?: number;
  deduction_pa?: number;
  coupon_barrier?: number;
  ki_barrier?: number;
  ko_barrier?: number;
  obs_freq?: 'monthly' | 'annual' | string;
  n_paths_coupon?: number;
  params?: Record<string, unknown>;
}

export interface QisCiticDiagnostics {
  preset_navs?: Record<string, { d: string; nav: number }[]>;
  preset_metrics?: Record<string, Record<string, QisMetrics>>;
  weight_series?: { d: string; w: number; w_target?: number; nav?: number }[];
  rebalance_quantiles?: Record<string, number>;
  factor_attribution?: {
    curves?: { d: string; vol: number; basis: number; rate: number; nav?: number }[];
    yearly?: { year: number | string; vol_pnl: number; basis_pnl: number; rate_pnl: number }[];
  };
  inspect_index?: Record<
    string,
    { fut_code: string; action: string; w_exec: number; w_target: number; dw: number }
  >;
  blotter_sample?: Record<string, unknown>[];
}

export interface QisMerqubeDiagnostics {
  layer1?: {
    nav?: {
      d: string;
      mquslva: number;
      spot: number;
      leverage: number;
      decrement_drag: number;
    }[];
  };
  layer2?: {
    coupon_path?: { d: string; coupon_pa: number; batch_id: number }[];
    payoff_schema?: Record<string, unknown>;
  };
  layer3?: {
    scatter?: {
      batch_id: number;
      remaining_years: number;
      mtm_pct: number;
      status: string;
      coupon_pa: number;
      start: string;
    }[];
    trs?: {
      receive_leg: number;
      pay_leg: number;
      net_mtm_pct: number;
      series?: { d: string; receive: number; pay: number; net_mtm_pct: number }[];
    };
  };
  lineage_kpis?: {
    avg_coupon_pa?: number;
    avg_tenure_years?: number;
    coupon_success_rate?: number;
    principal_preserve_rate?: number;
    ki_breach_rate?: number;
    n_batches?: number;
    n_live?: number;
  };
  roll_12m_hist?: { x0: number; x1: number; n: number; tail?: boolean }[];
  compare_nav?: { d: string; caie: number; mqautocl: number; spot: number; l1: number }[];
}

export type QisTengboMode = 'cohort' | 'book';

export interface QisTengboParams {
  mode?: QisTengboMode;
  variant?: string;
  enable_option?: boolean;
  enable_take_profit?: boolean;
  take_profit_pa?: number;
  fee_pa?: number;
  mmf_rate?: number;
  start?: string;
  end?: string;
  tenure_days?: number;
  book_launch_step?: number;
  book_max_cohorts?: number;
  refresh?: boolean;
  params?: Record<string, unknown>;
}

export interface QisTengboCohortSummary {
  inception?: string;
  end?: string;
  take_profit?: boolean;
  end_month?: number;
  total_return?: number;
  ann_return?: number;
  mdd?: number;
  calmar?: number;
  fut_return?: number;
  opt_return?: number;
  idx_return?: number;
  min_idle_ratio?: number;
}

export interface QisTengboDiagnostics {
  mode?: QisTengboMode | string;
  variant?: string;
  take_profit_rate?: number;
  cohort_summaries?: QisTengboCohortSummary[];
  attribution?: Record<string, { d: string; nav: number }[]>;
  data_notes?: string[];
}

export interface QisAutocallInspectResponse {
  date: string;
  strategy_type: string;
  market: string;
  universe: string;
  fut_code?: string;
  action?: string;
  w_target?: number;
  w_exec?: number;
  dw?: number;
  sigma_6m?: number;
  repo_q?: number;
  rate?: number;
  spot?: number;
  front_settle?: number;
  tranches?: Record<string, unknown>[];
  layer1?: Record<string, unknown>;
  scatter?: QisMerqubeDiagnostics['layer3'] extends { scatter?: infer S } ? S : unknown;
  trs?: Record<string, unknown>;
  n_live?: number;
}


export interface QisVolRvIvHistory {
  dates: string[];
  near_atm_call: (number | null)[];
  near_atm_put: (number | null)[];
  far_otm_call: (number | null)[];
  far_otm_put: (number | null)[];
  rv_30: (number | null)[];
  /** Call Skew near-month ATM call IV, same strike rule as the open. */
  call_skew_atm_iv?: (number | null)[];
  /** Call Skew near-month OTM call IV at the selected target delta. */
  call_skew_otm_iv?: (number | null)[];
  /** ATM(IV) − OTM(IV), absolute vol. */
  call_skew_iv_spread?: (number | null)[];
  /** Prior-window median of ATM(IV) − OTM(IV). Same rule as the hedge open. */
  call_skew_iv_spread_median?: (number | null)[];
  call_skew_iv_meta?: {
    target_otm_delta?: number;
    short_min_dte?: number;
    unit?: string;
    spread?: string;
    spread_median_window?: number;
    spread_median_min_obs?: number;
    spread_median?: string;
    iv_spread_filter_enabled?: boolean;
    iv_spread_max?: number;
    iv_spread_filter_rule?: string;
  };
  /** 1 on sessions the fixed-mode IV filter skipped a new vintage. */
  call_skew_iv_filter_skip?: number[];
  meta?: {
    target_otm_delta?: number;
    short_min_dte?: number;
    rv_window?: number;
    universe?: string;
    product?: string;
    unit?: string;
  };
}

export interface QisVolRvPremiumHistory {
  dates: string[];
  /** Unit mid/F (no lots, no L). Aliases of unit_*. */
  premium_receive: (number | null)[];
  premium_pay: (number | null)[];
  /** unit_receive / unit_pay when both legs open; null otherwise. */
  premium_ratio?: (number | null)[];
  /** Canonical unit names (same arrays as premium_*). */
  unit_receive?: (number | null)[];
  unit_pay?: (number | null)[];
  unit_ratio?: (number | null)[];
  /** Lot-weighted short mid / F (OTM4 actual collect vs prem_ref). */
  actual_short_unit?: (number | null)[];
  /** Σ |n|·mid·m_opt on short / long (CNY); cashflow_ratio includes L. */
  total_receive?: (number | null)[];
  total_pay?: (number | null)[];
  cashflow_ratio?: (number | null)[];
  meta?: {
    book_mode?: string;
    short_structure?: string;
    short_strike_mode?: string;
    chart_mode?: 'ratio' | 'receive_only' | 'pay_only' | string;
    unit?: string;
    ratio_def?: string;
    cashflow_ratio_def?: string;
    actual_short_unit_def?: string;
    universe?: string;
    product?: string;
  };
}

export interface QisCsvc300cBenchmark {
  code: string;
  name: string;
  source?: string;
  base_date: string;
  base_close: number;
  dates: string[];
  nav: number[];
  n_days: number;
  metrics?: Record<'1y' | '3y' | '5y' | 'max', QisMetrics>;
  yearly_metrics?: QisMetrics[];
  metrics_align_start?: string | null;
  metrics_align_end?: string | null;
  metrics_series_start?: string | null;
  metrics_series_end?: string | null;
}

export interface QisBacktestResponse {
  strategy_id: string;
  strategy_name: string;
  description: string;
  legs: { id: string; weight: number; product: string; tenor: string }[];
  params: {
    initial_nav: number;
    slippage_bp: number;
    fee_pct: number;
    cost_rate: number;
    rebalance: string;
    signal_lag: string;
    price: string;
    sizing?: string;
    [k: string]: unknown;
  };
  nav: { d: string; nav: number; sos: number }[];
  metrics: Record<'1y' | '3y' | '5y' | 'max', QisMetrics>;
  /** Calendar-year rows (nav rebased at each year start). */
  yearly_metrics?: QisMetrics[];
  summary: {
    start: string;
    end: string;
    n_days: number;
    final_nav: number;
    final_nav_multiple: number;
    total_cost: number;
    total_cost_option_vol_bump?: number;
    total_cost_option_fix_tc?: number;
    total_cost_option_pct?: number;
    total_cost_futures?: number;
    total_pnl?: number;
    first_open?: string;
  };
  pnl_decomposition?: QisPnLDecomposition;
  /** Daily greek PnL bars (calendar-vol). */
  pnl_daily_greeks?: QisDailyGreeks;
  signal?: QisSignalSeries;
  pnl_contribution?: QisPnLContribution;
  /** CSI 300 Vol RV Step1/2/3 ablation NAV paths. */
  ablation?: QisVolRvAblation;
  /** CSI 300 Vol RV daily PnL attribution. */
  pnl_attribution?: QisVolRvAttribution;
  /** CSI 300 Vol RV net greeks + dynamic leverage. */
  greeks_summary?: QisVolRvGreeksSummary;
  /** Near-ATM / far-OTM inverted IVs + 30D realised vol (strategy strike selection). */
  iv_history?: QisVolRvIvHistory;
  /** Daily open-day unit premium / forward (receive=short, pay=long). */
  premium_history?: QisVolRvPremiumHistory;
  /** QIS Basket risk-parity block. */
  basket?: QisBasketBlock;
  /** Vol RV ledger is stored beside the chart payload and loaded by date. */
  ledger?: {
    available: boolean;
    start?: string | null;
    end?: string | null;
    n_rows?: number;
    max_abs_gap?: number;
  };
  /** Higher-order moment diagnostics (Long Skew / Short Kurt / …). */
  hom?: QisHomDiagnostics;
  /** CITIC 波动生息 deep-dive block. */
  citic?: QisCiticDiagnostics;
  /** MerQube / CAIE 三层阶梯 deep-dive block. */
  merqube?: QisMerqubeDiagnostics;
  /** 腾波慧盈 deep-dive block. */
  tengbo?: QisTengboDiagnostics;
  /** Present on filtered Call Skew runs. Daily flags come from the engine open decision. */
  call_skew_open_daily?: {
    dates: string[];
    opened: number[];
    filtered: number[];
    spread?: (number | null)[];
    reason?: (string | null)[];
    iv_spread_max?: number;
    note?: string;
  };
  trade_blotter?: {
    trade_date?: string;
    action_type?: string;
    vintage_id?: string;
  }[];
  /** Result-store reuse: hit=true means engine was skipped. */
  _cache?: {
    hit: boolean;
    /** Alias of hit; present on cloud-tier responses. */
    cache_hit?: boolean;
    source?: 'db' | 'memory' | 'miss' | string;
    source_key?: string;
    /** Data fingerprint / latest trade-date watermark. */
    data_watermark?: string;
    /** Cloud SQL run id when persisted to Postgres. */
    run_id?: string;
    persisted?: boolean;
    db?: string;
    tenor_pair?: string;
    side_mode?: string;
    spread_mode?: string;
    signal_mode?: string;
  };
}

export function fetchQisStrategies(opts?: AbortSignal | FetchRetryOpts) {
  return getJsonWithRetry<{ strategies: QisStrategyInfo[] }>(
    '/api/v1/qis/strategies',
    _asRetryOpts(opts)
  );
}

export function fetchCsvc300cBenchmark(
  opts?: AbortSignal | FetchRetryOpts,
  align?: { start?: string | null; end?: string | null },
) {
  const q = new URLSearchParams();
  if (align?.start) q.set('align_start', String(align.start).slice(0, 10));
  if (align?.end) q.set('align_end', String(align.end).slice(0, 10));
  const qs = q.toString();
  return getJsonWithRetry<QisCsvc300cBenchmark>(
    `/api/v1/qis/benchmarks/csvc300c${qs ? `?${qs}` : ''}`,
    _asRetryOpts(opts),
  );
}

export function fetchQisBacktest(
  strategyId: string,
  refresh = false,
  opts?: AbortSignal | FetchRetryOpts,
  zWindow = 252,
  tenorPair: QisTenorPair = '3M-6M',
  sideMode: QisSideMode = 'both',
  spreadMode: QisSpreadMode = 'iv',
  signalMode: QisSignalMode = 'quantile',
  stopLoss = false,
  maxDrawdownTarget = 0.1,
  reboundRatio = 0.9,
  volRv?: QisVolRvParams,
  basket?: QisBasketParams,
  carry?: QisCarryParams,
  hom?: QisHomParams,
) {
  const q = new URLSearchParams();
  if (refresh) q.set('refresh', 'true');
  q.set('z_window', String(zWindow));
  q.set('tenor_pair', tenorPair);
  q.set('side_mode', sideMode);
  q.set('spread_mode', spreadMode);
  q.set('signal_mode', signalMode);
  if (stopLoss) {
    q.set('stop_loss', 'true');
    q.set('max_drawdown_target', String(maxDrawdownTarget));
    q.set('rebound_ratio', String(reboundRatio));
  }
  if (isHomStrategyId(strategyId) && hom) {
    if (hom.universe) q.set('universe', String(hom.universe));
    if (hom.rebalance) q.set('hom_rebalance', String(hom.rebalance));
    if (hom.preset) q.set('hom_preset', String(hom.preset));
    if (hom.inventory_mode) q.set('hom_inventory_mode', String(hom.inventory_mode));
    if (hom.deferred_tenor) q.set('hom_deferred_tenor', String(hom.deferred_tenor));
    if (hom.n_roll != null) q.set('hom_n_roll', String(hom.n_roll));
    if (hom.dte_min != null) q.set('hom_dte_min', String(hom.dte_min));
    if (hom.dte_max != null) q.set('hom_dte_max', String(hom.dte_max));
    if (hom.min_moneyness != null) q.set('hom_min_moneyness', String(hom.min_moneyness));
    if (hom.max_moneyness != null) q.set('hom_max_moneyness', String(hom.max_moneyness));
    if (hom.depth_mode) q.set('hom_depth_mode', String(hom.depth_mode));
    if (hom.sigma_k != null) q.set('hom_sigma_k', String(hom.sigma_k));
    if (hom.put_lev_cap != null) q.set('hom_put_lev_cap', String(hom.put_lev_cap));
    if (hom.stress_cap != null) q.set('hom_stress_cap', String(hom.stress_cap));
    if (hom.shock_pct != null) q.set('hom_shock_pct', String(hom.shock_pct));
    if (hom.corridor_preset) q.set('hom_corridor_preset', String(hom.corridor_preset));
    if (hom.option_fee_pct != null) q.set('option_fee_pct', String(hom.option_fee_pct));
    if (hom.option_slippage_pct != null) q.set('option_slippage_pct', String(hom.option_slippage_pct));
  }
  if (isVolRvStyleStrategyId(strategyId) && volRv) {
    if (volRv.universe) q.set('universe', String(volRv.universe));
    if (volRv.tilt) q.set('tilt', String(volRv.tilt));
    if (volRv.book_mode) q.set('book_mode', String(volRv.book_mode));
    if (volRv.short_structure) q.set('short_structure', String(volRv.short_structure));
    if (volRv.short_strike_mode) q.set('short_strike_mode', String(volRv.short_strike_mode));
    if (volRv.target_otm_delta != null) q.set('target_otm_delta', String(volRv.target_otm_delta));
    else if (isCallSkewStrategyId(strategyId)) {
      q.set('target_otm_delta', String(CALL_SKEW_TARGET_OTM_DELTA));
    }
    if (volRv.long_delta_threshold != null) {
      q.set('long_delta_threshold', String(volRv.long_delta_threshold));
    }
    if (volRv.lambda_tilt != null) q.set('lambda_tilt', String(volRv.lambda_tilt));
    if (volRv.l_min != null) q.set('l_min', String(volRv.l_min));
    if (volRv.l_max != null) q.set('l_max', String(volRv.l_max));
    if (volRv.hedger_mode) q.set('hedger_mode', String(volRv.hedger_mode));
    if (volRv.option_fee_pct != null) q.set('option_fee_pct', String(volRv.option_fee_pct));
    if (volRv.option_slippage_pct != null) {
      q.set('option_slippage_pct', String(volRv.option_slippage_pct));
    }
    if (volRv.futures_fee_pct != null) q.set('futures_fee_pct', String(volRv.futures_fee_pct));
    if (volRv.futures_slippage_pct != null) {
      q.set('futures_slippage_pct', String(volRv.futures_slippage_pct));
    }
    if (volRv.fix_tc != null) q.set('fix_tc', String(volRv.fix_tc));
    if (volRv.use_vol_bump_tc != null) {
      q.set('use_vol_bump_tc', volRv.use_vol_bump_tc ? 'true' : 'false');
    }
    if (isCallSkewStrategyId(strategyId)) {
      q.set('vega_hedge_open', volRv.vega_hedge_open ? 'true' : 'false');
      if (volRv.iv_spread_filter_enabled) {
        q.set('iv_spread_filter_enabled', 'true');
        q.set('iv_spread_max', String(volRv.iv_spread_max ?? 0));
      }
      if (volRv.include_call_skew_open_daily) {
        q.set('include_call_skew_open_daily', 'true');
      }
    }
    if (volRv.ablation != null) q.set('ablation', volRv.ablation ? 'true' : 'false');
  }
  if (strategyId === 'cross_calendar_carry' && carry) {
    if (carry.open_every_n != null) q.set('carry_open_every_n', String(carry.open_every_n));
    if (carry.n_roll != null) q.set('carry_n_roll', String(carry.n_roll));
    if (carry.daily_budget_frac != null) q.set('carry_budget_frac', String(carry.daily_budget_frac));
    if (carry.short_min_dte != null) q.set('carry_short_min_dte', String(carry.short_min_dte));
  }
  if (strategyId === 'qis_basket' && basket) {
    if (basket.method) q.set('basket_method', String(basket.method));
    if (basket.target_vol != null) q.set('target_vol', String(basket.target_vol));
    if (basket.cvar_alpha != null) q.set('cvar_alpha', String(basket.cvar_alpha));
    if (basket.lookback != null) q.set('basket_lookback', String(basket.lookback));
    if (basket.rebalance != null) q.set('basket_rebalance', String(basket.rebalance));
    if (basket.universe) q.set('basket_universe', String(basket.universe));
    if (basket.specs) q.set('basket_specs', String(basket.specs));
    else if (basket.members) q.set('basket_members', String(basket.members));
    else if (basket.signals?.length) q.set('basket_signals', basket.signals.join(','));
    if (basket.tenor_pair) q.set('tenor_pair', String(basket.tenor_pair));
    if (basket.side_mode) q.set('side_mode', String(basket.side_mode));
    if (basket.spread_mode) q.set('spread_mode', String(basket.spread_mode));
  }
  const qs = q.toString();
  const retry = _asRetryOpts(opts);
  // Heavy QIS engines (Vol RV / Basket cold miss) can exceed one gateway wait;
  // keep retries but prefer fewer, longer-backed-off attempts over spam.
  return getJsonWithRetry<QisBacktestResponse>(
    `/api/v1/qis/backtest/${strategyId}?${qs}`,
    {
      ...retry,
      // Fewer retries: long engines already hold the connection; spam looks like cold-start loops.
      maxAttempts: retry.maxAttempts ?? 4,
      baseDelayMs: retry.baseDelayMs ?? 3000,
      maxDelayMs: retry.maxDelayMs ?? 25000,
    }
  );
}

export interface QisLedgerRow {
  trade_date?: string;
  ticker: string;
  asset_type?: string;
  leg_role?: string;
  multiplier?: number | null;
  prev_close?: number | null;
  close_price?: number | null;
  prev_pos?: number | null;
  trade_qty?: number | null;
  avg_trade_price?: number | null;
  curr_pos?: number | null;
  holding_pnl?: number | null;
  trading_pnl?: number | null;
  total_pnl?: number | null;
  /** Hedge-pt residual δ·m (stored; ledger UI no longer shows Δ_pt). */
  eod_hedge_pt_delta?: number | null;
  /** Dollar Δ = δ·m·F (always F; no ÷100). */
  eod_delta?: number | null;
  eod_gamma?: number | null;
  eod_vega?: number | null;
  eod_theta?: number | null;
  forward?: number | null;
  strike?: number | null;
  cp?: string | null;
  expiry?: string | null;
  spot?: number | null;
  trade_days?: number | null;
}

export interface QisBlotterRow {
  trade_date?: string;
  ticker: string;
  asset_type?: string;
  leg_role?: string;
  action_type: string;
  vintage_id?: string | null;
  qty?: number | null;
  trade_price?: number | null;
  notional?: number | null;
}

export interface QisLedgerSummary {
  holding_pnl: number;
  trading_pnl: number;
  total_pnl: number;
  n_trades: number;
  eod_hedge_pt_delta: number | null;
  /** Dollar Δ = Σ δ·m·F (always F; no ÷100). */
  eod_delta: number | null;
  eod_gamma: number | null;
  eod_vega: number | null;
  eod_theta: number | null;
  option_short_margin: number | null;
  futures_margin: number | null;
  total_margin_required: number | null;
  margin_to_nav_ratio: number | null;
  margin_note?: string | null;
  fee?: number;
}

export interface QisLedgerGreeksSeriesPoint {
  d: string;
  call_eod_delta: number;
  put_eod_delta: number;
  future_eod_delta: number;
  total_eod_delta: number;
  call_eod_gamma: number;
  put_eod_gamma: number;
  future_eod_gamma: number;
  total_eod_gamma: number;
  call_eod_vega: number;
  put_eod_vega: number;
  future_eod_vega: number;
  total_eod_vega: number;
  call_eod_theta: number;
  put_eod_theta: number;
  future_eod_theta: number;
  total_eod_theta: number;
}

export interface QisLedgerResponse {
  strategy_id: string;
  view: 'day' | 'aggregate';
  trade_date: string | null;
  dates: string[];
  rows: QisLedgerRow[];
  blotter: QisBlotterRow[];
  summary: QisLedgerSummary;
  greeks_series?: QisLedgerGreeksSeriesPoint[];
}

export function fetchQisLedger(
  params: (QisVolRvParams & QisHomParams & QisBasketParams) & {
    strategy_id?: string;
    trade_date?: string | null;
    view?: 'day' | 'aggregate';
    refresh?: boolean;
    z_window?: number;
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = new URLSearchParams();
  q.set('view', params.view || 'day');
  if (params.trade_date) q.set('trade_date', params.trade_date);
  if (params.refresh) q.set('refresh', 'true');
  if (params.universe) q.set('universe', String(params.universe));
  if (params.tilt) q.set('tilt', String(params.tilt));
  if (params.book_mode) q.set('book_mode', String(params.book_mode));
  if (params.short_structure) q.set('short_structure', String(params.short_structure));
  if (params.short_strike_mode) q.set('short_strike_mode', String(params.short_strike_mode));
  if (params.target_otm_delta != null) q.set('target_otm_delta', String(params.target_otm_delta));
  if (params.long_delta_threshold != null) q.set('long_delta_threshold', String(params.long_delta_threshold));
  if (params.lambda_tilt != null) q.set('lambda_tilt', String(params.lambda_tilt));
  if (params.l_min != null) q.set('l_min', String(params.l_min));
  if (params.l_max != null) q.set('l_max', String(params.l_max));
  if (params.hedger_mode) q.set('hedger_mode', String(params.hedger_mode));
  if (params.option_fee_pct != null) q.set('option_fee_pct', String(params.option_fee_pct));
  if (params.option_slippage_pct != null) q.set('option_slippage_pct', String(params.option_slippage_pct));
  if (params.futures_fee_pct != null) q.set('futures_fee_pct', String(params.futures_fee_pct));
  if (params.futures_slippage_pct != null) q.set('futures_slippage_pct', String(params.futures_slippage_pct));
  if (params.fix_tc != null) q.set('fix_tc', String(params.fix_tc));
  if (params.use_vol_bump_tc != null) {
    q.set('use_vol_bump_tc', params.use_vol_bump_tc ? 'true' : 'false');
  }
  if (params.vega_hedge_open != null) {
    q.set('vega_hedge_open', params.vega_hedge_open ? 'true' : 'false');
  }
  if (params.iv_spread_filter_enabled) {
    q.set('iv_spread_filter_enabled', 'true');
    q.set('iv_spread_max', String(params.iv_spread_max ?? 0));
  }
  // HOM ledger knobs
  if (params.rebalance && params.strategy_id !== 'qis_basket') q.set('hom_rebalance', String(params.rebalance));
  if (params.preset) q.set('hom_preset', String(params.preset));
  if (params.inventory_mode) q.set('hom_inventory_mode', String(params.inventory_mode));
  if (params.deferred_tenor) q.set('hom_deferred_tenor', String(params.deferred_tenor));
  if (params.n_roll != null) q.set('hom_n_roll', String(params.n_roll));
  if (params.dte_min != null) q.set('hom_dte_min', String(params.dte_min));
  if (params.dte_max != null) q.set('hom_dte_max', String(params.dte_max));
  if (params.min_moneyness != null) q.set('hom_min_moneyness', String(params.min_moneyness));
  if (params.max_moneyness != null) q.set('hom_max_moneyness', String(params.max_moneyness));
  if (params.depth_mode) q.set('hom_depth_mode', String(params.depth_mode));
  if (params.sigma_k != null) q.set('hom_sigma_k', String(params.sigma_k));
  if (params.put_lev_cap != null) q.set('hom_put_lev_cap', String(params.put_lev_cap));
  if (params.stress_cap != null) q.set('hom_stress_cap', String(params.stress_cap));
  if (params.shock_pct != null) q.set('hom_shock_pct', String(params.shock_pct));
  if (params.corridor_preset) q.set('hom_corridor_preset', String(params.corridor_preset));
  if (params.method) q.set('basket_method', String(params.method));
  if (params.target_vol != null) q.set('target_vol', String(params.target_vol));
  if (params.cvar_alpha != null) q.set('cvar_alpha', String(params.cvar_alpha));
  if (params.lookback != null) q.set('basket_lookback', String(params.lookback));
  if (params.rebalance != null && params.strategy_id === 'qis_basket') {
    q.set('basket_rebalance', String(params.rebalance));
  }
  if (params.specs) q.set('basket_specs', String(params.specs));
  else if (params.members) q.set('basket_members', String(params.members));
  if (params.universe && params.strategy_id === 'qis_basket') q.set('basket_universe', String(params.universe));
  if (params.z_window != null) q.set('z_window', String(params.z_window));
  if (params.tenor_pair) q.set('tenor_pair', String(params.tenor_pair));
  if (params.side_mode) q.set('side_mode', String(params.side_mode));
  if (params.spread_mode) q.set('spread_mode', String(params.spread_mode));
  const sid = params.strategy_id || 'csi300_vol_rv';
  const retry = _asRetryOpts(opts);
  return getJsonWithRetry<QisLedgerResponse>(
    `/api/v1/qis/backtest/${encodeURIComponent(sid)}/ledger?${q}`,
    {
      ...retry,
      maxAttempts: retry.maxAttempts ?? 4,
      baseDelayMs: retry.baseDelayMs ?? 1500,
      maxDelayMs: retry.maxDelayMs ?? 12000,
    },
  );
}

/** Calendar-vol or Vol RV holdings Excel (date/contract/dir/qty/price). */
export function qisHoldingsExcelUrl(
  strategyId: string,
  zWindow = 252,
  tenorPair: QisTenorPair = '3M-6M',
  sideMode: QisSideMode = 'both',
  spreadMode: QisSpreadMode = 'iv',
  signalMode: QisSignalMode = 'quantile',
  stopLoss = false,
  maxDrawdownTarget = 0.1,
  reboundRatio = 0.9,
  volRv?: QisVolRvParams,
) {
  const q = new URLSearchParams();
  q.set('z_window', String(zWindow));
  q.set('tenor_pair', tenorPair);
  q.set('side_mode', sideMode);
  q.set('spread_mode', spreadMode);
  q.set('signal_mode', signalMode);
  if (stopLoss) {
    q.set('stop_loss', 'true');
    q.set('max_drawdown_target', String(maxDrawdownTarget));
    q.set('rebound_ratio', String(reboundRatio));
  }
  if (isVolRvStyleStrategyId(strategyId) && volRv) {
    if (volRv.universe) q.set('universe', String(volRv.universe));
    if (volRv.tilt) q.set('tilt', String(volRv.tilt));
    if (volRv.book_mode) q.set('book_mode', String(volRv.book_mode));
    if (volRv.short_structure) q.set('short_structure', String(volRv.short_structure));
    if (volRv.short_strike_mode) q.set('short_strike_mode', String(volRv.short_strike_mode));
    if (volRv.target_otm_delta != null) q.set('target_otm_delta', String(volRv.target_otm_delta));
    else if (isCallSkewStrategyId(strategyId)) {
      q.set('target_otm_delta', String(CALL_SKEW_TARGET_OTM_DELTA));
    }
    if (volRv.long_delta_threshold != null) {
      q.set('long_delta_threshold', String(volRv.long_delta_threshold));
    }
    if (volRv.lambda_tilt != null) q.set('lambda_tilt', String(volRv.lambda_tilt));
    if (volRv.l_min != null) q.set('l_min', String(volRv.l_min));
    if (volRv.l_max != null) q.set('l_max', String(volRv.l_max));
    if (volRv.hedger_mode) q.set('hedger_mode', String(volRv.hedger_mode));
    if (volRv.option_fee_pct != null) q.set('option_fee_pct', String(volRv.option_fee_pct));
    if (volRv.option_slippage_pct != null) {
      q.set('option_slippage_pct', String(volRv.option_slippage_pct));
    }
    if (volRv.futures_fee_pct != null) q.set('futures_fee_pct', String(volRv.futures_fee_pct));
    if (volRv.futures_slippage_pct != null) {
      q.set('futures_slippage_pct', String(volRv.futures_slippage_pct));
    }
    if (volRv.fix_tc != null) q.set('fix_tc', String(volRv.fix_tc));
    if (volRv.use_vol_bump_tc != null) {
      q.set('use_vol_bump_tc', volRv.use_vol_bump_tc ? 'true' : 'false');
    }
    if (isCallSkewStrategyId(strategyId)) {
      q.set('vega_hedge_open', volRv.vega_hedge_open ? 'true' : 'false');
      if (volRv.iv_spread_filter_enabled) {
        q.set('iv_spread_filter_enabled', 'true');
        q.set('iv_spread_max', String(volRv.iv_spread_max ?? 0));
      }
    }
  }
  q.set('persist', 'true');
  return `/api/v1/qis/backtest/${encodeURIComponent(strategyId)}/holdings.xlsx?${q}`;
}

export async function fetchTengboHuiyingRun(
  body: QisTengboParams,
  opts?: AbortSignal | FetchRetryOpts,
): Promise<QisBacktestResponse> {
  const retry = _asRetryOpts(opts);
  const { params: nested, ...rest } = body;
  const payload = {
    ...rest,
    ...(nested || {}),
    params: {
      ...(nested || {}),
      mode: rest.mode ?? (nested as { mode?: string } | undefined)?.mode,
      variant: rest.variant,
      enable_option: rest.enable_option,
      enable_take_profit: rest.enable_take_profit,
      take_profit_pa: rest.take_profit_pa,
      fee_pa: rest.fee_pa,
      mmf_rate: rest.mmf_rate,
      start: rest.start,
      end: rest.end,
      tenure_days: rest.tenure_days,
      book_launch_step: rest.book_launch_step,
      book_max_cohorts: rest.book_max_cohorts,
    },
  };
  return postJsonWithRetry<QisBacktestResponse>('/api/v1/qis/tengbo-huiying/run', payload, {
    ...retry,
    maxAttempts: retry.maxAttempts ?? 6,
    baseDelayMs: retry.baseDelayMs ?? 2000,
    maxDelayMs: retry.maxDelayMs ?? 20000,
  });
}

export async function fetchAutocallSnowballRun(
  body: QisAutocallParams,
  signal?: AbortSignal,
): Promise<QisBacktestResponse> {
  const { params: nested, ...rest } = body;
  const payload = {
    ...rest,
    ...(nested || {}),
    params: {
      ...(nested || {}),
      preset: rest.preset ?? (nested as { preset?: number } | undefined)?.preset,
      compare_presets: rest.compare_presets,
      vol_target: rest.vol_target,
      max_exposure: rest.max_exposure,
      deduction_pa: rest.deduction_pa,
      coupon_barrier: rest.coupon_barrier,
      ki_barrier: rest.ki_barrier,
      ko_barrier: rest.ko_barrier,
      obs_freq: rest.obs_freq,
      n_paths_coupon: rest.n_paths_coupon,
      max_weight: rest.max_weight,
      lock_threshold: rest.lock_threshold,
      upper_cap: rest.upper_cap,
      lower_floor: rest.lower_floor,
    },
  };
  return postJson<QisBacktestResponse>('/api/v1/qis/autocall-snowball/run', payload, signal);
}

export async function fetchAutocallSnowballInspect(
  args: {
    date: string;
    strategy_type?: QisAutocallStrategyType | string;
    market?: string;
    universe?: string;
    start?: string;
    end?: string;
    preset?: number;
    vol_target?: number;
    deduction_pa?: number;
    coupon_barrier?: number;
  },
  signal?: AbortSignal,
): Promise<QisAutocallInspectResponse> {
  const q = new URLSearchParams();
  q.set('date', args.date);
  if (args.strategy_type) q.set('strategy_type', String(args.strategy_type));
  if (args.market) q.set('market', String(args.market));
  if (args.universe) q.set('universe', String(args.universe));
  if (args.start) q.set('start', args.start);
  if (args.end) q.set('end', args.end);
  if (args.preset != null) q.set('preset', String(args.preset));
  if (args.vol_target != null) q.set('vol_target', String(args.vol_target));
  if (args.deduction_pa != null) q.set('deduction_pa', String(args.deduction_pa));
  if (args.coupon_barrier != null) q.set('coupon_barrier', String(args.coupon_barrier));
  return getJson<QisAutocallInspectResponse>(
    `/api/v1/qis/autocall-snowball/inspect-date?${q}`,
    signal,
  );
}
