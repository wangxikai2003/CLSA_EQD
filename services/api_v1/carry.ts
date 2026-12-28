/**
 * Carry research API client — listed futures only.
 * Do NOT import synth-tenors / continuous helpers here.
 */
import { getJsonWithRetry, type FetchRetryOpts, _asRetryOpts } from './http';

export type CarryMode = 'vs_anchor' | 'consecutive';
export type AxisMode = 'expiry' | 'rank' | 'tenor';
export type SpreadSign = 'realised_minus_implied' | 'implied_minus_realised';

export type CarryInstrument = {
  id: string;
  asset_class: string;
  asset_class_label: string;
  name: string;
  status: string;
  reason?: string | null;
  source_db?: string | null;
  latest_date?: string | null;
  date_start?: string | null;
  n_contracts_latest?: number | null;
  db_priority?: string[];
};

export type CarryUniverseResponse = {
  asset_classes: { id: string; label: string; instruments: string[] }[];
  instruments: CarryInstrument[];
  method?: string;
};

export type CarryPoint = {
  contract: string;
  contract_ym?: string;
  expiry: string;
  rank: number;
  rank_label: string;
  F: number;
  F_ref?: number | null;
  ref_contract?: string | null;
  delta_t?: number | null;
  implied_carry?: number | null;
  realised_carry?: number | null;
  spread?: number | null;
  mom_3m?: number | null;
  flags?: string[];
  incomplete_forward?: boolean;
  x?: string | number;
};

export type CarryCurveResponse = {
  asset?: string;
  as_of_date?: string;
  carry_mode?: CarryMode;
  source_db?: string;
  latest_date?: string;
  status?: string;
  reason?: string;
  points?: CarryPoint[];
  best_mom_contract?: string | null;
  worst_mom_contract?: string | null;
  curves?: CarryCurveResponse[];
};

export type CarryPanelResponse = {
  asset: string;
  status?: string;
  reason?: string;
  source_db?: string;
  latest_date?: string;
  carry_mode?: CarryMode;
  implied_panel: { d: string; tenor: string; contract: string; expiry: string; v: number | null; incomplete_forward?: boolean; flags?: string[] }[];
  realised_panel: { d: string; tenor: string; contract: string; expiry: string; v: number | null; incomplete_forward?: boolean; flags?: string[] }[];
  spread_panel: { d: string; tenor: string; contract: string; expiry: string; v: number | null; incomplete_forward?: boolean; flags?: string[] }[];
  spread_series: { d: string; implied: number | null; realised: number | null; spread: number | null; contract?: string; incomplete_forward?: boolean }[];
  kpis: Record<string, number | string | null | undefined>;
};

function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue;
    sp.set(k, String(v));
  }
  return sp.toString();
}

export function fetchCarryUniverse(opts?: AbortSignal | FetchRetryOpts) {
  return getJsonWithRetry<CarryUniverseResponse>('/api/v1/carry/universe', _asRetryOpts(opts));
}

export function fetchCarryCurve(
  params: {
    assets: string;
    as_of_date: string;
    carry_mode?: CarryMode;
    anchor?: string;
    axis_mode?: AxisMode;
    momentum_lookback?: number;
    horizon?: string;
    unit?: 'ann' | 'basis';
    spread_sign?: SpreadSign;
    deseasonalize?: boolean;
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryCurveResponse>(`/api/v1/carry/curve?${q}`, _asRetryOpts(opts));
}

export function fetchCarryPanel(
  params: {
    asset: string;
    start_date: string;
    end_date: string;
    carry_mode?: CarryMode;
    anchor?: string;
    horizon?: string;
    unit?: 'ann' | 'basis';
    spread_sign?: SpreadSign;
    tenor_focus?: string;
    momentum_lookback?: number;
    deseasonalize?: boolean;
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryPanelResponse>(`/api/v1/carry/panel?${q}`, _asRetryOpts(opts));
}

export type CarryResearchContract = {
  rank: number;
  rank_label: string;
  contract: string;
  contract_ym: string;
  expiry: string;
  expiry_estimated: boolean;
  dte: number;
  close: number;
  prev_close?: number | null;
  daily_change?: number | null;
  ref_contract?: string | null;
  ref_close?: number | null;
  delta_t?: number | null;
  implied_carry?: number | null;
  price_basis?: number | null;
  flags?: string[];
};

export type CarryCmPoint = {
  tenor_m: number;
  tau: number;
  price?: number | null;
  flag?: string | null;
  implied_carry?: number | null;
};

export type CarryResearchCurve = {
  asset?: string;
  as_of_date?: string;
  requested_as_of?: string;
  carry_mode?: CarryMode;
  anchor?: string;
  live_anchor?: {
    rank_label: string;
    contract: string;
    requested_anchor: string;
    shifted: boolean;
  } | null;
  unit?: 'ann' | 'basis';
  source_db?: string;
  latest_date?: string;
  status?: string;
  reason?: string;
  contracts?: CarryResearchContract[];
  constant_maturity?: CarryCmPoint[];
  n_listed?: number;
  display_curve?: {
    dte: number;
    expiry: string;
    close: number;
    rank_label?: string | null;
    contract?: string | null;
    interpolated?: boolean;
  }[];
  suggested_pair?: {
    near_contract: string;
    far_contract: string;
    overlap_days: number;
    near_rank: string;
    far_rank: string;
  } | null;
};

export type CarryOverviewResponse = {
  asset?: string;
  as_of_date?: string;
  status?: string;
  reason?: string;
  pair?: {
    near_contract: string;
    far_contract: string;
    near_rank: string;
    far_rank: string;
    delta_t?: number | null;
  };
  kpis?: {
    implied_carry?: number | null;
    price_basis?: number | null;
    seasonally_adjusted_carry?: number | null;
    zscore?: number | null;
    percentile?: number | null;
    momentum?: number | null;
    momentum_lookback?: number;
    regime?: string | null;
    sample_size?: number;
    insufficient_history?: boolean;
  };
  seasonally_adjusted_carry?: { status: string; reason?: string };
  data_quality?: {
    expiry_estimated?: boolean;
    latest_date?: string;
    stale_vs_requested?: boolean;
    n_contracts?: number;
    status?: string;
  };
  alerts?: { id: string; text: string }[];
  ranking?: {
    asset: string;
    status: string;
    implied_carry?: number | null;
    percentile?: number | null;
    zscore?: number | null;
    momentum?: number | null;
    pair?: string | null;
    reason?: string | null;
    insufficient_history?: boolean;
  }[];
  definitions?: Record<string, string>;
};

export type CarryRollYieldResponse = {
  asset?: string;
  as_of_date?: string;
  status?: string;
  reason?: string;
  unit?: string;
  segments?: {
    near_contract: string;
    far_contract: string;
    near_rank: string;
    far_rank: string;
    near_expiry?: string;
    far_expiry?: string;
    delta_t?: number | null;
    theoretical_long_roll_yield?: number | null;
    theoretical_short_roll_yield?: number | null;
  }[];
  holding?: {
    status?: string;
    reason?: string;
    multiplier?: number;
    multiplier_source?: string;
    roll_dte?: number;
    rolls?: number;
    total_pnl?: number;
    ann_pnl?: number | null;
    ann_vol?: number | null;
    sharpe?: number | null;
    max_drawdown?: number | null;
    series?: { d: string; contract: string; pnl: number; close?: number; rolled?: boolean; missing?: boolean }[];
    note?: string;
  };
  fixed_pair_relative_return?: {
    horizon?: string;
    unit?: string;
    series?: {
      d: string;
      near_contract?: string | null;
      far_contract?: string | null;
      fixed_pair_relative_return?: number | null;
      incomplete_forward?: boolean;
      exit_date?: string | null;
      flags?: string[];
    }[];
    note?: string;
  };
  fixed_pair_relative_return_note?: string;
  theoretical_note?: string;
};

export type CarryCalendarSpreadResponse = {
  asset?: string;
  as_of_date?: string;
  status?: string;
  reason?: string;
  near_contract?: string;
  far_contract?: string;
  direction?: string;
  qty_near?: number;
  qty_far?: number;
  multiplier?: number | null;
  multiplier_source?: string;
  current?: {
    d: string;
    near_close: number;
    far_close: number;
    spread: number;
    log_spread: number;
    implied_carry?: number | null;
    price_basis?: number | null;
  } | null;
  stats?: {
    n?: number;
    mean?: number | null;
    std?: number | null;
    zscore?: number | null;
    percentile?: number | null;
    insufficient?: boolean;
  };
  history?: {
    d: string;
    near_close: number;
    far_close: number;
    spread: number;
    log_spread: number;
    implied_carry?: number | null;
    price_basis?: number | null;
  }[];
  holding_horizon_days?: number;
  latest_holding_pnl?: number | null;
  holding_samples?: number;
  pnl_formula?: string;
  definitions?: Record<string, string>;
};

export type CarryMomentumResponse = {
  asset?: string;
  as_of_date?: string;
  status?: string;
  reason?: string;
  near_contract?: string;
  far_contract?: string;
  lookback?: number;
  unit?: string;
  fixed_pair_series?: {
    d: string;
    implied_carry?: number | null;
    momentum?: number | null;
    near_contract?: string;
    far_contract?: string;
  }[];
  constant_maturity_series?: {
    d: string;
    implied_carry?: number | null;
    momentum?: number | null;
    flag?: string | null;
  }[];
  current?: {
    d: string;
    implied_carry?: number | null;
    momentum?: number | null;
  } | null;
  level_stats?: {
    n?: number;
    mean?: number | null;
    zscore?: number | null;
    percentile?: number | null;
    insufficient?: boolean;
  };
  quadrant?: {
    d: string;
    implied_carry: number;
    momentum: number;
    regime: string;
  } | null;
  quadrant_history?: {
    d: string;
    implied_carry: number;
    momentum: number;
    regime: string;
  }[];
  definitions?: Record<string, string>;
  conditional_returns?: { status: string; reason?: string };
};

export function fetchCarryOverview(
  params: {
    asset: string;
    as_of_date: string;
    start_date: string;
    end_date: string;
    carry_mode?: CarryMode;
    anchor?: string;
    unit?: 'ann' | 'basis';
    lookback?: number;
    assets?: string;
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryOverviewResponse>(`/api/v1/carry/overview?${q}`, _asRetryOpts(opts));
}

export function fetchCarryResearchCurve(
  params: {
    asset: string;
    as_of_date: string;
    carry_mode?: CarryMode;
    anchor?: string;
    unit?: 'ann' | 'basis';
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryResearchCurve>(`/api/v1/carry/research-curve?${q}`, _asRetryOpts(opts));
}

export function fetchCarryRollYield(
  params: {
    asset: string;
    as_of_date: string;
    start_date: string;
    end_date: string;
    roll_dte?: number;
    horizon?: string;
    unit?: 'ann' | 'basis';
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryRollYieldResponse>(`/api/v1/carry/roll-yield?${q}`, _asRetryOpts(opts));
}

export function fetchCarryCalendarSpread(
  params: {
    asset: string;
    as_of_date: string;
    start_date: string;
    end_date: string;
    near?: string;
    far?: string;
    direction?: 'long_near_short_far' | 'short_near_long_far';
    qty_near?: number;
    qty_far?: number;
    horizon_days?: number;
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryCalendarSpreadResponse>(`/api/v1/carry/calendar-spread?${q}`, _asRetryOpts(opts));
}

export function fetchCarryMomentum(
  params: {
    asset: string;
    as_of_date: string;
    start_date: string;
    end_date: string;
    near?: string;
    far?: string;
    lookback?: number;
    unit?: 'ann' | 'basis';
  },
  opts?: AbortSignal | FetchRetryOpts,
) {
  const q = qs(params as any);
  return getJsonWithRetry<CarryMomentumResponse>(`/api/v1/carry/momentum?${q}`, _asRetryOpts(opts));
}
