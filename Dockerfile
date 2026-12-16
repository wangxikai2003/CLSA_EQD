# Exotic Option Architect — frontend + FastAPI + CFFEX JW-SVI SQLite
FROM node:22-alpine AS frontend
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install
COPY index.html index.tsx App.tsx types.ts tsconfig.json vite.config.ts metadata.json ./
COPY components ./components
COPY services ./services
COPY utils ./utils
COPY store ./store
COPY hooks ./hooks
COPY public ./public
RUN npm run build && test -f dist/index.html && test -f dist/event-driven/earnings_vrp_dashboard.html && ls -la dist

FROM python:3.11-slim
WORKDIR /app
# USE_GCS_DATA=1 (default for Cloud Run): do not bake bulky sqlite/parquet;
# runtime pulls from GCS via data_paths / live_sync (needs GCS_BUCKET_NAME + ADC).
# USE_GCS_DATA=0: bake market files from build context (local/offline images).
ARG USE_GCS_DATA=1
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY backend /app/backend
RUN mkdir -p /app/data

# Small artifacts always shipped (not market sqlite/parquet).
COPY data/corr_web_matrices.json /app/data/corr_web_matrices.json
COPY data/corr_mark_universe.csv /app/data/corr_mark_universe.csv
COPY data/corr_ndx_implied_crp_manifest.json /app/data/corr_ndx_implied_crp_manifest.json
COPY data/corr_spx_implied_crp_manifest.json /app/data/corr_spx_implied_crp_manifest.json
COPY data/corr_hsi_implied_crp_manifest.json /app/data/corr_hsi_implied_crp_manifest.json

# Runtime imports corr_mark_cmds.py / corr_mark_local.py / corr_mark_cmds_mapping.py
COPY research/correlation /app/research/correlation

COPY scripts/build_qis_results.py /app/scripts/build_qis_results.py
COPY scripts/rebase_qis_source_key.py /app/scripts/rebase_qis_source_key.py
COPY scripts/init_db.py /app/scripts/init_db.py
COPY scripts/migrate_local_to_gcp.py /app/scripts/migrate_local_to_gcp.py

# Optional bake-in when USE_GCS_DATA=0 and files are present in the build context.
# With production .dockerignore excluding *.sqlite/*.parquet this layer is a no-op.
COPY data/ /tmp/clsa_data_ctx/
RUN set -e; \
  if [ "$USE_GCS_DATA" = "0" ]; then \
    echo "==> USE_GCS_DATA=0: baking market files from context"; \
    for f in \
      cffex_vol.sqlite rates_eod.parquet index_spot.parquet csvc300c_wi.parquet commodity_fut.sqlite \
      commodity_vol_au.sqlite commodity_vol_sc.sqlite commodity_vol_gc.sqlite \
      commodity_vol_cl.sqlite commodity_vol_es.sqlite vol_spread_levels.parquet \
      corr_mark_cmds_panel.parquet corr_realized_timeseries.parquet \
      us_realized_corr_timeseries.parquet ndx_implied_corr_surface.parquet \
      corr_ndx_implied_crp.parquet corr_spx_implied_crp.parquet corr_hsi_implied_crp.parquet \
      qis_results.sqlite \
    ; do \
      if [ -f "/tmp/clsa_data_ctx/$f" ]; then cp -f "/tmp/clsa_data_ctx/$f" "/app/data/$f"; fi; \
    done; \
    cd /app/backend && PYTHONPATH=/app/backend python -c \
      "from api.v1.synth_tenors import get_cached_payload, write_disk_cache; from pathlib import Path; \
p=get_cached_payload(refresh=True); write_disk_cache(p, Path('/app/data/synth_tenors_cache.json.gz')); \
print('synth cache', len(p.get('products',[])))"; \
    cd /app && PYTHONPATH=/app/backend python scripts/build_qis_results.py quantile; \
    cd /app && PYTHONPATH=/app/backend python scripts/rebase_qis_source_key.py; \
  else \
    echo "==> USE_GCS_DATA=1: thin image — market data from GCS at runtime"; \
  fi; \
  rm -rf /tmp/clsa_data_ctx

COPY --from=frontend /app/dist /app/dist
ENV PORT=8080
ENV DATABASE_URL=
ENV GCS_BUCKET_NAME=
ENV GCS_MARKET_PREFIX=market/
ENV GCS_CACHE_PREFIX=qis_cache/
ENV ENGINE_VERSION=v1.0.0
ENV LOCAL_CACHE_DIR=/tmp/clsa_eqd_cache
ENV ENABLE_LOCAL_FALLBACK=true
ENV LIVE_DATA_DIR=/tmp/clsa_live_data
ENV SYNC_LIVE_ON_START=0
EXPOSE 8080
CMD exec uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-8080}

# deploy-stamp 20261214T094500Z thin-gcs
