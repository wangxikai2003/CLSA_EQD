-- CLSA_EQD Cloud SQL schema (idempotent)
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS dim_assets (
  asset_id SERIAL PRIMARY KEY,
  ticker VARCHAR(32) NOT NULL,
  asset_class VARCHAR(24) NOT NULL,
  region VARCHAR(16),
  multiplier NUMERIC(12,4),
  extra_meta JSONB,
  UNIQUE (ticker, asset_class)
);

CREATE TABLE IF NOT EXISTS ts_market_eod (
  asset_id INT NOT NULL REFERENCES dim_assets(asset_id),
  trade_date DATE NOT NULL,
  spot_close DOUBLE PRECISION,
  fut_front DOUBLE PRECISION,
  iv_30d DOUBLE PRECISION,
  rv_20d DOUBLE PRECISION,
  rfr_rate DOUBLE PRECISION,
  div_yield DOUBLE PRECISION,
  PRIMARY KEY (asset_id, trade_date)
);

CREATE TABLE IF NOT EXISTS ts_vol_surface_params (
  asset_id INT NOT NULL REFERENCES dim_assets(asset_id),
  trade_date DATE NOT NULL,
  tenor_days INT NOT NULL,
  model_type VARCHAR(16) NOT NULL,
  params_json JSONB,
  atm_vol DOUBLE PRECISION,
  skew_25d DOUBLE PRECISION,
  PRIMARY KEY (asset_id, trade_date, tenor_days, model_type)
);

CREATE TABLE IF NOT EXISTS qis_backtest_runs (
  run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  cache_key CHAR(64) NOT NULL,
  strategy_type VARCHAR(48) NOT NULL,
  universe_code VARCHAR(32) NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  data_watermark VARCHAR(128) NOT NULL,
  engine_version VARCHAR(16) NOT NULL,
  params_json JSONB NOT NULL,
  summary_metrics JSONB NOT NULL,
  ledger_gcs_uri TEXT,
  status VARCHAR(16) NOT NULL DEFAULT 'READY',
  hit_count INT NOT NULL DEFAULT 1,
  last_accessed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  payload_json JSONB
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_qis_hot_cache_hit
  ON qis_backtest_runs (cache_key) WHERE status = 'READY';

CREATE INDEX IF NOT EXISTS idx_qis_strategy_browse
  ON qis_backtest_runs (strategy_type, universe_code, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_qis_params_gin
  ON qis_backtest_runs USING GIN (params_json jsonb_path_ops);

CREATE INDEX IF NOT EXISTS idx_qis_lru_cleanup
  ON qis_backtest_runs (last_accessed_at ASC) WHERE status = 'READY';

CREATE INDEX IF NOT EXISTS idx_qis_cache_key_status
  ON qis_backtest_runs (cache_key, status);

CREATE TABLE IF NOT EXISTS qis_daily_nav (
  run_id UUID NOT NULL REFERENCES qis_backtest_runs(run_id) ON DELETE CASCADE,
  trade_date DATE NOT NULL,
  nav DOUBLE PRECISION NOT NULL,
  daily_pnl DOUBLE PRECISION,
  delta_pnl DOUBLE PRECISION,
  gamma_pnl DOUBLE PRECISION,
  vega_pnl DOUBLE PRECISION,
  theta_pnl DOUBLE PRECISION,
  regime_state SMALLINT,
  PRIMARY KEY (run_id, trade_date)
);

CREATE TABLE IF NOT EXISTS rag_knowledge_chunks (
  chunk_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_path TEXT NOT NULL,
  symbol_name TEXT NOT NULL DEFAULT '',
  module_tag VARCHAR(48) NOT NULL DEFAULT 'general',
  content_hash CHAR(64) NOT NULL,
  semantic_summary TEXT NOT NULL,
  latex_formulas TEXT NOT NULL DEFAULT '',
  raw_code TEXT NOT NULL,
  embedding vector(768),
  tsv tsvector,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Idempotent harden for DBs created before NOT NULL defaults
ALTER TABLE rag_knowledge_chunks ALTER COLUMN symbol_name SET DEFAULT '';
ALTER TABLE rag_knowledge_chunks ALTER COLUMN module_tag SET DEFAULT 'general';
ALTER TABLE rag_knowledge_chunks ALTER COLUMN latex_formulas SET DEFAULT '';
ALTER TABLE rag_knowledge_chunks ALTER COLUMN updated_at SET DEFAULT NOW();
UPDATE rag_knowledge_chunks SET symbol_name = '' WHERE symbol_name IS NULL;
UPDATE rag_knowledge_chunks SET module_tag = 'general' WHERE module_tag IS NULL;
UPDATE rag_knowledge_chunks SET latex_formulas = '' WHERE latex_formulas IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_rag_source_symbol
  ON rag_knowledge_chunks (source_path, COALESCE(symbol_name, ''));

CREATE INDEX IF NOT EXISTS idx_rag_tsv_gin
  ON rag_knowledge_chunks USING GIN (tsv);

CREATE INDEX IF NOT EXISTS idx_rag_embedding_hnsw
  ON rag_knowledge_chunks USING hnsw (embedding vector_cosine_ops);

-- Quant Copilot chat persistence (Cloud SQL; not GCS)
-- workspace_key scopes a shared desk history (cross-device / cross-person).
CREATE TABLE IF NOT EXISTS agent_chat_sessions (
  session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  client_key VARCHAR(64),
  workspace_key VARCHAR(64) NOT NULL DEFAULT 'clsa-eqd',
  author_label VARCHAR(80),
  module_tag VARCHAR(48),
  view_name VARCHAR(80),
  title TEXT,
  meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_client
  ON agent_chat_sessions (client_key, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_workspace
  ON agent_chat_sessions (workspace_key, updated_at DESC);

CREATE TABLE IF NOT EXISTS agent_chat_messages (
  message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id UUID NOT NULL REFERENCES agent_chat_sessions(session_id) ON DELETE CASCADE,
  role VARCHAR(16) NOT NULL,
  content TEXT NOT NULL,
  ui_context_json JSONB,
  citations_json JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agent_chat_messages_session
  ON agent_chat_messages (session_id, created_at ASC);
