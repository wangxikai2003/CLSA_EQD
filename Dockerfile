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
# USE_GCS_DATA=1: skip baking bulky sqlite/parquet into the image; runtime pulls
# from GCS via data_paths.resolve (requires GCS_BUCKET_NAME + ADC on Cloud Run).
ARG USE_GCS_DATA=0
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY backend /app/backend
# Default path: bake market + QIS cache into the image (no GCP creds required).
# When building with --build-arg USE_GCS_DATA=1, these COPY lines still run unless
# the build context excludes them via .dockerignore GCS mode — prefer leaving
# USE_GCS_DATA=0 until Cloud SQL + GCS are provisioned and migrate_local_to_gcp.py
# has been run. See docs/DATABASE_HANDOFF.md §10.
COPY data/cffex_vol.sqlite /app/data/cffex_vol.sqlite
COPY data/rates_eod.parquet /app/data/rates_eod.parquet
COPY data/index_spot.parquet /app/data/index_spot.parquet
# Slim commodity futures-only DB (~20MB); full commodity_vol.sqlite (~1.4G) not shipped.
# Product extracts for Vol RV: AU/SC domestic + GC/CL/ES overseas (COMEX/NYMEX/CME).
COPY data/commodity_fut.sqlite /app/data/commodity_fut.sqlite
COPY data/commodity_vol_au.sqlite /app/data/commodity_vol_au.sqlite
COPY data/commodity_vol_sc.sqlite /app/data/commodity_vol_sc.sqlite
COPY data/commodity_vol_gc.sqlite /app/data/commodity_vol_gc.sqlite
COPY data/commodity_vol_cl.sqlite /app/data/commodity_vol_cl.sqlite
COPY data/commodity_vol_es.sqlite /app/data/commodity_vol_es.sqlite
COPY data/vol_spread_levels.parquet /app/data/vol_spread_levels.parquet
# Realized Correlation web panels (Market/Spread Corr tabs).
# Runtime reads corr_web_matrices.json (see realized_corr_service). Do not COPY
# data/corr_web_matrices.parquet or data/corr_web_build_manifest.json unless that
# loader is switched off JSON — they are research artifacts, not image inputs.
COPY data/corr_mark_cmds_panel.parquet /app/data/corr_mark_cmds_panel.parquet
COPY data/corr_realized_timeseries.parquet /app/data/corr_realized_timeseries.parquet
COPY data/us_realized_corr_timeseries.parquet /app/data/us_realized_corr_timeseries.parquet
COPY data/ndx_implied_corr_surface.parquet /app/data/ndx_implied_corr_surface.parquet
COPY data/corr_ndx_implied_crp.parquet /app/data/corr_ndx_implied_crp.parquet
COPY data/corr_ndx_implied_crp_manifest.json /app/data/corr_ndx_implied_crp_manifest.json
COPY data/corr_spx_implied_crp.parquet /app/data/corr_spx_implied_crp.parquet
COPY data/corr_spx_implied_crp_manifest.json /app/data/corr_spx_implied_crp_manifest.json
COPY data/corr_hsi_implied_crp.parquet /app/data/corr_hsi_implied_crp.parquet
COPY data/corr_hsi_implied_crp_manifest.json /app/data/corr_hsi_implied_crp_manifest.json

COPY data/corr_web_matrices.json /app/data/corr_web_matrices.json
COPY data/corr_mark_universe.csv /app/data/corr_mark_universe.csv
# Runtime imports corr_mark_cmds.py / corr_mark_local.py / corr_mark_cmds_mapping.py
# from this tree (pairwise 500s with "No module named corr_mark_cmds" if they are absent).
# The rest of the Corr research pipeline stays on research/correlation-phase1.
COPY research/correlation /app/research/correlation
# Ship precomputed QIS results (also rebuilt below if missing / stale source).
# With Cloud SQL hot-cache + GCS ledgers this file is optional at runtime.
COPY data/qis_results.sqlite /app/data/qis_results.sqlite
# Pre-bake synth-tenors JSON so first Spread request is near-instant
RUN cd /app/backend && PYTHONPATH=/app/backend python -c "from api.v1.synth_tenors import get_cached_payload, write_disk_cache; p=get_cached_payload(refresh=True); write_disk_cache(p, __import__('pathlib').Path('/app/data/synth_tenors_cache.json.gz')); print('synth cache', len(p.get('products',[])))"
# Refresh quantile cache against image data mtimes; rebase shipped garch_z rows
# to the same source_key (full garch rebuild is heavy; arch pinned for on-demand).
COPY scripts/build_qis_results.py /app/scripts/build_qis_results.py
COPY scripts/rebase_qis_source_key.py /app/scripts/rebase_qis_source_key.py
COPY scripts/init_db.py /app/scripts/init_db.py
COPY scripts/migrate_local_to_gcp.py /app/scripts/migrate_local_to_gcp.py
RUN cd /app && PYTHONPATH=/app/backend python scripts/build_qis_results.py quantile
RUN cd /app && PYTHONPATH=/app/backend python scripts/rebase_qis_source_key.py
COPY --from=frontend /app/dist /app/dist
ENV PORT=8080
# Cloud storage toggles (override on Cloud Run; empty = local SQLite/Parquet fallback)
ENV DATABASE_URL=
ENV GCS_BUCKET_NAME=
ENV GCS_MARKET_PREFIX=market/
ENV GCS_CACHE_PREFIX=qis_cache/
ENV ENGINE_VERSION=v1.0.0
ENV LOCAL_CACHE_DIR=/tmp/clsa_eqd_cache
ENV ENABLE_LOCAL_FALLBACK=true
EXPOSE 8080
CMD exec uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-8080}

# deploy-stamp 20261124T170257Z
