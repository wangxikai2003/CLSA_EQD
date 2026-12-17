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
