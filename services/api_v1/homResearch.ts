import { API_BASE, cache, getJson, postJson } from './http';

export const HOM_SKEWNESS = 'hom_research_skewness';
export const HOM_KURTOSIS = 'hom_research_kurtosis';

const BASE = '/api/v1/hom-research';

export type Row = Record<string, any>;
export type HomConfig = Record<string, any>;
export type Columns = Record<string, any[]>;

export interface HomOptions {
  universes: { key: string; product: string; fut_root: string; label: string }[];
  strategies: { id: string; name: string; weights: string[] }[];
  directions: string[];
  selection_modes: string[];
  sizing_modes: string[];
  missing_strike_modes: string[];
  execution_modes: string[];
  cost_modes?: { key: string; label: string }[];
  buckets: string[];
  weight_definitions: Record<string, string>;
  engine_version: string;
  defaults: Record<string, HomConfig>;
}

export interface HomExperimentMeta {
  id: string;
  strategy_id: string;
  name: string | null;
  universe: string;
  direction: string;
  config_hash: string;
  status: 'queued' | 'running' | 'done' | 'error' | string;
  progress: number;
  stage: string | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  saved: boolean;
  cost_mode?: string;
  metrics: Row | null;
  config?: HomConfig;
}

export interface PortfolioBlock {
  performance: Row;
  risk: Row & { stress: Row[]; utilisation: Row[] };
  exposure: { latest: Row; average: Row; max_abs: Row; max_loss: number; stress_loss: Row };
  trading: Row;
  attribution: Row;
}

export interface WeightLeg {
  contract: string;
  strike: number;
  cp: string;
  moneyness: number;
  delta: number;
  iv: number;
  lots: number;
  bucket: string;
  vega: number;
  notional: number;
}

export interface WeightSnapshot {
  date: string;
  expiry: string;
  forward: number;
  actual: WeightLeg[];
  theoretical: WeightLeg[];
  strip: Row | null;
}

export interface HomSummary extends PortfolioBlock {
  id: string;
  name: string | null;
  strategy_id: string;
  strategy_name: string;
  universe: string;
  product: string;
  direction: string;
  execution: { cost_mode?: string; cost_mode_label?: string; mode: string; price_source: string; estimated: boolean; proxy: string; lag_days: number };
  replication_note: string;
  multipliers: { option: number; futures: number };
  daily: Columns;
  regimes: Row[];
  reference: Columns;
  theoretical: (PortfolioBlock & { corr_with_actual: number | null; daily: Columns; risk_applied: boolean }) | null;
  weights: Row & { snapshots: WeightSnapshot[]; selection: Row };
  risk_events: { counts: Record<string, number>; events: Row[] };
  risk_limits_cny: Record<string, number>;
  stress_series: Columns;
  stress_scenarios: Row[];
  data_quality: Row;
  config: HomConfig;
  config_hash: string;
  runtime_sec: number;
}

export interface Page<T = Row> {
  total: number;
  items: T[];
}

export interface PositionsPage extends Page {
  by_contract: Row[] | null;
}

export interface WeightComparison {
  id: string;
  method: string;
  definition: string;
  kernel: string;
  order: number;
  available_dates: string[];
  snapshot: WeightSnapshot | null;
  selection: Row;
  replication_note: string;
  comparison: { actual: Row; theoretical: Row | null };
}

function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  });
  const s = q.toString();
  return s ? `?${s}` : '';
}

async function send<T>(path: string, body: unknown): Promise<T> {
  // A rerun with the same config must create a fresh job, so bypass the shared 15s POST cache.
  cache.delete(JSON.stringify({ path, body }));
  return postJson<T>(path, body);
}

export const fetchHomOptions = () => getJson<HomOptions>(`${BASE}/options`);

export const fetchHomDataRange = (universe: string) =>
  getJson<{ universe: string; start: string; end: string; n_days: number; bid_ask_available: boolean }>(
    `${BASE}/data-range${query({ universe })}`,
  );

export const submitHomBacktest = (strategy_id: string, config: HomConfig, name?: string, save = true) =>
  send<HomExperimentMeta>(`${BASE}/backtest`, { strategy_id, config, name: name || null, save });

export const listHomExperiments = (strategy_id?: string, limit = 50) =>
  getJson<{ items: HomExperimentMeta[] }>(`${BASE}/experiments${query({ strategy_id, limit })}`);

export const fetchHomStatus = (id: string) => getJson<HomExperimentMeta>(`${BASE}/experiments/${id}/status`);

export const fetchHomSummary = (id: string) => getJson<HomSummary>(`${BASE}/experiments/${id}`);

export const updateHomExperiment = (id: string, meta: { name?: string; saved?: boolean }) =>
  send<HomExperimentMeta>(`${BASE}/experiments/${id}`, meta);

export async function deleteHomExperiment(id: string) {
  const path = `${BASE}/experiments/${id}`;
  const res = await fetch(`${API_BASE}${path}`, { method: 'DELETE' });
  if (!res.ok) throw new Error(`${res.status} ${path}: ${await res.text()}`);
  return res.json() as Promise<{ deleted: string }>;
}

export const fetchHomVintages = (id: string, p: { date?: string; offset?: number; limit?: number } = {}) =>
  getJson<Page>(`${BASE}/experiments/${id}/vintages${query(p)}`);

export const fetchHomPositions = (
  id: string,
  p: { date?: string; vintage_id?: string; contract?: string; offset?: number; limit?: number },
) => getJson<PositionsPage>(`${BASE}/experiments/${id}/positions${query(p)}`);

export const fetchHomLegs = (id: string, p: { vintage_id?: string; contract?: string; limit?: number }) =>
  getJson<{ items: Row[] }>(`${BASE}/experiments/${id}/legs${query(p)}`);

export const fetchHomWeights = (id: string, date?: string) =>
  getJson<WeightComparison>(`${BASE}/experiments/${id}/weights${query({ date })}`);
