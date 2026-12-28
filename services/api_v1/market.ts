import { FetchRetryOpts, _asRetryOpts, getJson, getJsonWithRetry, postJson } from './http';

export interface JwCalibRequest {
  ttm: number;
  strikes: number[];
  ivs: number[];
  forward: number;
  method?: 'SLSQP' | 'BFGS' | 'LS';
}

export interface JwCalibResponse {
  jw: { v: number; psi: number; p: number; c: number; vtild: number };
  raw: { a: number; b: number; rho: number; m: number; sigma: number };
  rmse: number;
  mae: number;
  max_residual?: number;
  arbitrage: { butterfly_ok: boolean; g_min: number };
  arbitrage_check?: {
    min_g: number;
    has_butterfly_arbitrage: boolean;
    has_calendar_arbitrage: boolean;
    calendar_min_gap?: number;
  };
}

export function calibrateJwSvi(req: JwCalibRequest, signal?: AbortSignal) {
  return postJson<JwCalibResponse>('/api/v1/calibration/jwsvi', req, signal);
}

export function fetchYieldCurve(
  params?: { market?: 'CN' | 'US' | string; codes?: string; asof?: string; history?: string },
  signal?: AbortSignal
) {
  const q = new URLSearchParams();
  if (params?.market) q.set('market', params.market);
  if (params?.codes) q.set('codes', params.codes);
  if (params?.asof) q.set('asof', params.asof);
  if (params?.history) q.set('history', params.history);
  const qs = q.toString();
  return getJson<any>(`/api/v1/market/yield-curve${qs ? `?${qs}` : ''}`, signal);
}

export function fetchVolCone(product = 'IO', signal?: AbortSignal) {
  return getJson<any>(`/api/v1/market/vol-cone?product=${encodeURIComponent(product)}`, signal);
}

export type MarketCap = 'surface' | 'tquote' | 'cone' | 'rviv' | 'dgamma' | 'moments';

export interface MarketProduct {
  id: string;
  label: string;
  group: string;
  group_label: string;
  kind: string;
  available: boolean;
  caps: Record<MarketCap, boolean>;
}

export function fetchMarketProducts(signal?: AbortSignal) {
  return getJson<{ products: MarketProduct[] }>('/api/v1/market/products', signal);
}

export function fetchMarketSurface(product: string, date?: string, side = 'otm', signal?: AbortSignal) {
  const q = new URLSearchParams({ product, side });
  if (date) q.set('date', date);
  return getJson<any>(`/api/v1/market/surface?${q}`, signal);
}

export interface MomentHistBin {
  x0: number;
  x1: number;
  mid: number;
  count: number;
}

export interface MomentStatBlock {
  n: number;
  mean: number;
  std: number;
  min: number;
  p10: number;
  p25: number;
  median: number;
  p75: number;
  p90: number;
  max: number;
  skew: number | null;
  kurt: number | null;
  current: number | null;
  current_pct: number | null;
  current_z: number | null;
}

export interface MarketMomentsResponse {
  window: number;
  window_label?: string;
  windows: number[];
  window_labels?: Record<string, string>;
  defs: Record<string, string>;
  skipped: Array<{ id: string; reason: string }>;
  series: Array<{
    id: string;
    source: string;
    n: number;
    asof: string;
    current: { m1: number; m2: number; m3: number; m4: number };
    stats?: Record<'m1' | 'm2' | 'm3' | 'm4', MomentStatBlock>;
    hist: Record<'m1' | 'm2' | 'm3' | 'm4', MomentHistBin[]>;
    path: Array<{ d: string; m1: number; m2: number; m3: number; m4: number }>;
  }>;
}

export function fetchMarketMoments(products?: string[], window = 63, signal?: AbortSignal) {
  const q = new URLSearchParams({ window: String(window) });
  if (products?.length) q.set('products', products.join(','));
  return getJson<MarketMomentsResponse>(`/api/v1/market/moments?${q}`, signal);
}

export type RvIvPredictMode = 'rv' | 'bench';
export type RvIvPredictSource = 'futures' | 'spot';

export interface RvIvPredictResponse {
  product: string;
  product_name?: string;
  mode: RvIvPredictMode;
  method?: string;
  source?: string;
  asof?: string | null;
  first_date?: string | null;
  end_date?: string | null;
  sample_length?: number;
  quotes: Record<string, number | null | undefined>;
  current: Record<string, number | null | undefined>;
  stats?: Record<string, number | string>;
  series: Array<Record<string, number | string | null | undefined> & { d: string }>;
  benchmark?: { product: string; base: string; bid_to_mid: number } | null;
}

export function fetchRvIvPredict(
  params?: {
    product?: string;
    mode?: RvIvPredictMode;
    source?: RvIvPredictSource;
    benchmark?: string;
  },
  signal?: AbortSignal
) {
  const q = new URLSearchParams();
  q.set('product', params?.product || 'IO');
  q.set('mode', params?.mode || 'rv');
  q.set('source', params?.source || 'futures');
  if (params?.benchmark) q.set('benchmark', params.benchmark);
  return getJson<RvIvPredictResponse>(`/api/v1/market/rv-iv-predict?${q}`, signal);
}

export function fetchTQuote(product: string, date?: string, expiry?: string, signal?: AbortSignal) {
  const q = new URLSearchParams({ product });
  if (date) q.set('date', date);
  if (expiry) q.set('expiry', expiry);
  return getJson<any>(`/api/v1/market/tquote?${q}`, signal);
}

export interface DollarGammaCell {
  expiry: string;
  strike: number;
  call: number;
  put: number;
  net: number;
  call_oi: number;
  put_oi: number;
}

export interface DollarGammaResponse {
  product: string;
  trade_date: string;
  multiplier: number;
  convention: string;
  formula: string;
  note: string;
  spot: number | null;
  n_quotes: number;
  n_used: number;
  n_skipped_no_iv: number;
  n_skipped_no_oi: number;
  expiries: string[];
  strikes: number[];
  cells: DollarGammaCell[];
  by_strike: Array<{ strike: number; call: number; put: number; net: number }>;
}

export function fetchDollarGamma(product: string, date?: string, signal?: AbortSignal) {
  const q = new URLSearchParams({ product });
  if (date) q.set('date', date);
  return getJson<DollarGammaResponse>(`/api/v1/market/dollar-gamma?${q}`, signal);
}

export type SynthTenorKey = '3M' | '6M' | '9M' | '18M';
export type SynthLegKind = SynthTenorKey | 'SPOT';
export type SynthAssetClass = 'all' | 'equity' | 'commodity';

export interface SynthTenorPoint {
  d: string;
  settle: number;
  legs: string[];
  leg_dtm: number[];
  w0: number;
  extrapolated?: boolean;
  kind?: 'synth' | 'spot';
}

export interface SynthProductMeta {
  /** Wind futures root (IH/IF/IM, CU, …) — not option root HO/IO/MO */
  product: string;
  db_key?: string;
  fut: string;
  name: string;
  asset_class: 'equity' | 'commodity';
  spot_code?: string | null;
  wind_root?: string;
  bbg?: string;
  exch?: string;
  has_spot: boolean;
}

export interface SynthTenorsResponse {
  tenors: SynthTenorKey[];
  leg_kinds: SynthLegKind[];
  tenor_days: Record<string, number>;
  products: SynthProductMeta[];
  levels: Record<string, Partial<Record<SynthLegKind, SynthTenorPoint[]>>>;
  coverage: Record<string, Record<string, number>>;
  commodity_enabled: boolean;
  commodity_db?: string | null;
  code_convention?: string;
  spot_source: string;
  method: string;
}

export function fetchSynthTenors(
  refresh = false,
  assetClass: SynthAssetClass = 'all',
  opts?: AbortSignal | FetchRetryOpts
) {
  const o = _asRetryOpts(opts);
  const q = new URLSearchParams();
  if (refresh) q.set('refresh', 'true');
  if (assetClass && assetClass !== 'all') q.set('asset_class', assetClass);
  const qs = q.toString();
  return getJsonWithRetry<SynthTenorsResponse>(
    `/api/v1/market/synth-tenors${qs ? `?${qs}` : ''}`,
    o
  );
}

export type VolTenorKey = '1M' | '3M' | '6M' | '12M';
export type VolMoneyness = 'ATM' | 'OTM' | 'ITM';
export type VolFamily = 'RV' | 'IV';

export interface VolSpreadsResponse {
  tenors: VolTenorKey[];
  moneyness: VolMoneyness[];
  families: VolFamily[];
  products: { product: string; db_key: string; asset_class: 'equity' | 'commodity' }[];
  levels: Record<
    string,
    {
      RV: Partial<Record<VolTenorKey, { d: string; v: number }[]>>;
      IV: Partial<Record<VolTenorKey, Partial<Record<VolMoneyness, { d: string; v: number }[]>>>>;
    }
  >;
  coverage: Record<string, unknown>;
  unit: string;
  method: string;
  source: string;
}

export function fetchVolSpreads(
  assetClass: 'equity' | 'commodity' | 'all' = 'equity',
  refresh = false,
  opts?: AbortSignal | FetchRetryOpts
) {
  const o = _asRetryOpts(opts);
  const q = new URLSearchParams({ asset_class: assetClass });
  if (refresh) q.set('refresh', 'true');
  return getJsonWithRetry<VolSpreadsResponse>(`/api/v1/market/vol-spreads?${q}`, o);
}
