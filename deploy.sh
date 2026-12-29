#!/usr/bin/env bash
# Deploy main to Cloud Run (us-west1). Does not push git.
set -euo pipefail
cd "$(dirname "$0")"

SERVICE="${SERVICE:-exotic-option-architect-peter-xikaiwang}"
REGION="${REGION:-us-west1}"
PROJECT="${PROJECT:-}"

# --- local machine: gcloud often installed but not on PATH ---
_GCLOUD_CANDIDATES=(
  "${HOME}/google-cloud-sdk-install/google-cloud-sdk/bin"
  "${HOME}/google-cloud-sdk/bin"
  "/opt/homebrew/Caskroom/google-cloud-sdk/latest/google-cloud-sdk/bin"
  "/usr/local/Caskroom/google-cloud-sdk/latest/google-cloud-sdk/bin"
)
for _d in "${_GCLOUD_CANDIDATES[@]}"; do
  if [[ -x "${_d}/gcloud" ]]; then
    export PATH="${_d}:$PATH"
    break
  fi
done
# Prefer Anaconda Python for gcloud (bundled 3.14 can break on this Mac)
if [[ -z "${CLOUDSDK_PYTHON:-}" && -x "${HOME}/anaconda3/bin/python3" ]]; then
  export CLOUDSDK_PYTHON="${HOME}/anaconda3/bin/python3"
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
if [[ "$BRANCH" != "main" && "${ALLOW_NON_MAIN_DEPLOY:-}" != "1" ]]; then
  echo "Refusing to deploy from '$BRANCH'."
  echo "Cloud Run ships only from main. Set ALLOW_NON_MAIN_DEPLOY=1 to override."
  exit 1
fi

# --- AGENTS.md hard gates (text-only rules previously failed to stop regressions) ---
# 1) Never deploy while a stash exists: stash+checkout is how Event tip work was
#    left off main while a logo/QIS deploy shipped from an older tip.
if [[ -n "$(git stash list 2>/dev/null || true)" && "${ALLOW_STASH_DEPLOY:-}" != "1" ]]; then
  echo "Refusing to deploy: git stash is not empty."
  echo "AGENTS.md forbids stash-as-transport. Commit/push WIP to wip/<task>, drop or apply the stash, or set ALLOW_STASH_DEPLOY=1."
  git stash list | head -20
  exit 1
fi

# 2) Refuse if a recently-updated origin/cursor/* tip still has unmerged app-source
#    commits (the Event tab rollback mode: feature lived only on cursor/VST-111).
if [[ "${ALLOW_UNMERGED_REMOTES:-}" != "1" ]]; then
  git fetch origin --prune --quiet 2>/dev/null || true
  _unmerged=()
  _cutoff_epoch="$(python3 - <<'PY'
import time
print(int(time.time()) - 3 * 24 * 3600)
PY
)"
  while IFS=$'\t' read -r ref epoch; do
    [[ -z "${ref:-}" ]] && continue
    branch="${ref#refs/remotes/origin/}"
    case "$branch" in
      main|HEAD|cursor/HEAD) continue ;;
      cursor/*) ;;
      *) continue ;;
    esac
    [[ "${epoch:-0}" -lt "${_cutoff_epoch}" ]] && continue
    # `git cherry` marks patch-equivalent commits with '-'; only '+' means
    # content still missing from main (survives cherry-pick SHA mismatch).
    _pending="$(git cherry HEAD "$ref" 2>/dev/null | awk '/^\+/ {print $2}' || true)"
    [[ -z "${_pending}" ]] && continue
    _hit_files=""
    _hit_commits=""
    while IFS= read -r _sha; do
      [[ -z "${_sha}" ]] && continue
      _touch="$(git diff-tree --no-commit-id --name-only -r "$_sha" -- \
        App.tsx components public backend services index.html index.tsx 2>/dev/null || true)"
      if [[ -n "${_touch}" ]]; then
        _hit_commits+="${_sha}"$'\n'
        _hit_files+="${_touch}"$'\n'
      fi
    done <<< "${_pending}"
    if [[ -n "${_hit_commits}" ]]; then
      _unmerged+=("$branch")
      echo "==> unmerged recent tip: origin/$branch"
      echo "$_hit_commits" | awk 'NF{print}' | while read -r _sha; do
        git log -1 --oneline "$_sha"
      done
      echo "$_hit_files" | awk 'NF && !seen[$0]++' | head -20
      echo
    fi
  done < <(git for-each-ref --format='%(refname)\t%(committerdate:unix)' refs/remotes/origin/cursor 2>/dev/null || true)

  if ((${#_unmerged[@]})); then
    echo "Refusing to deploy: recent origin/cursor/* tips have app-source commits not in main."
    echo "Merge/cherry-pick them first (this is how Event tab changes were dropped), or set ALLOW_UNMERGED_REMOTES=1."
    printf '  - %s\n' "${_unmerged[@]}"
    exit 1
  fi
fi

# Thin / GCS deploy (default): market sqlite lives on GCS, not in the build context.
USE_GCS_DATA="${USE_GCS_DATA:-1}"
if [[ "$USE_GCS_DATA" != "1" && ! -f data/cffex_vol.sqlite ]]; then
  echo "Missing data/cffex_vol.sqlite (not in git; ~150MB local copy)."
  echo "From the parent vol_trading repo (one level up, not this git root):"
  echo "  cd .. && bash scripts/sync_db_to_app.sh"
  echo "Or rebuild then sync:"
  echo "  cd .. && python pipeline/build_vol_db.py && python pipeline/materialize_svi_matrices.py && bash scripts/sync_db_to_app.sh"
  echo "Or deploy thin against GCS: USE_GCS_DATA=1 ./deploy.sh"
  exit 1
fi
if [[ "$USE_GCS_DATA" == "1" ]]; then
  echo "==> USE_GCS_DATA=1 thin deploy (market data from GCS at runtime)"
fi

if ! command -v gcloud >/dev/null 2>&1; then
  echo "gcloud not found on PATH."
  echo "This machine usually has: ${HOME}/google-cloud-sdk-install/google-cloud-sdk/bin/gcloud"
  echo "Or install: brew install --cask google-cloud-sdk"
  echo "See also: ../quant_research/docs/CLOUD_RUN_DEPLOY_HANDOFF.md (sibling repo) or ask the vol_trading agent."
  exit 1
fi

if [[ -z "$PROJECT" ]]; then
  PROJECT="$(gcloud config get-value project 2>/dev/null || true)"
fi
if [[ -z "$PROJECT" || "$PROJECT" == "(unset)" ]]; then
  echo "Set GCP project: gcloud config set project YOUR_PROJECT_ID"
  exit 1
fi

PREV="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.latestReadyRevisionName)' 2>/dev/null || true)"

# --- Cloud SQL + GCS (3-tier QIS hot cache) + thin market overlay ---
# Defaults match production desk wiring; override via env before calling deploy.sh.
CLOUDSQL_INSTANCE="${CLOUDSQL_INSTANCE:-${PROJECT}:us-west1:clsa-eqd-pg}"
GCS_BUCKET_NAME="${GCS_BUCKET_NAME:-ai-studio-bucket-1028820556246-us-west1}"
GCS_MARKET_PREFIX="${GCS_MARKET_PREFIX:-clsa-eqd-data/}"
GCS_CACHE_PREFIX="${GCS_CACHE_PREFIX:-clsa-eqd-data/qis_cache/}"
ENABLE_LOCAL_FALLBACK="${ENABLE_LOCAL_FALLBACK:-false}"
# Market files load on demand through data_paths; background sync is throttled
# under request-based billing.
SYNC_LIVE_ON_START="${SYNC_LIVE_ON_START:-0}"
LIVE_DATA_DIR="${LIVE_DATA_DIR:-/tmp/clsa_live_data}"
# Init schema once:  DATABASE_URL=... PYTHONPATH=backend python scripts/init_db.py
# Migrate local:     PYTHONPATH=backend python scripts/migrate_local_to_gcp.py
_DEPLOY_EXTRA=()
if [[ -n "${CLOUDSQL_INSTANCE:-}" ]]; then
  _DEPLOY_EXTRA+=(--add-cloudsql-instances "${CLOUDSQL_INSTANCE}")
fi
_ENV_PAIRS=()
[[ -n "${DATABASE_URL:-}" ]] && _ENV_PAIRS+=("DATABASE_URL=${DATABASE_URL}")
_ENV_PAIRS+=("GCS_BUCKET_NAME=${GCS_BUCKET_NAME}")
_ENV_PAIRS+=("GCS_MARKET_PREFIX=${GCS_MARKET_PREFIX}")
_ENV_PAIRS+=("GCS_CACHE_PREFIX=${GCS_CACHE_PREFIX}")
_ENV_PAIRS+=("ENGINE_VERSION=${ENGINE_VERSION:-v1.0.0}")
_ENV_PAIRS+=("LOCAL_CACHE_DIR=${LOCAL_CACHE_DIR:-/tmp/clsa_eqd_cache}")
_ENV_PAIRS+=("ENABLE_LOCAL_FALLBACK=${ENABLE_LOCAL_FALLBACK}")
_ENV_PAIRS+=("SYNC_LIVE_ON_START=${SYNC_LIVE_ON_START}")
_ENV_PAIRS+=("LIVE_DATA_DIR=${LIVE_DATA_DIR}")
_IFS_SAVE=$IFS
IFS=,
_DEPLOY_EXTRA+=(--update-env-vars "${_ENV_PAIRS[*]}")
IFS=$_IFS_SAVE

echo "==> Deploying $SERVICE to $REGION (project=$PROJECT) with no traffic shift"
# Bash 3.2 + set -u: empty "${arr[@]}" is unbound; use ${arr[@]+...} guard.
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --project "$PROJECT" \
  --allow-unauthenticated \
  --memory 4Gi \
  --cpu 2 \
  --concurrency 40 \
  --timeout 900 \
  --min-instances 0 \
  --max-instances 3 \
  --cpu-throttling \
  --cpu-boost \
  ${_DEPLOY_EXTRA[@]+"${_DEPLOY_EXTRA[@]}"} \
  --no-traffic \
  --quiet

# Pin the source-built revision BEFORE clear-volume-mounts. `services update`
# cannot take --no-traffic and may mint a new revision from the still-serving
# (old) tip; latestCreated after that would smoke/cutover the wrong image.
REV="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.latestCreatedRevisionName)')"
echo "==> Source revision $REV (previous ready: ${PREV:-none})"

# AI Studio mounts GCS over /app/dist — strip so Vite build from image is served.
echo "==> Removing AI Studio /app/dist volume mount (traffic stays on previous ready until cutover)"
gcloud run services update "$SERVICE" \
  --region "$REGION" \
  --project "$PROJECT" \
  --clear-volume-mounts \
  --clear-volumes \
  --quiet

echo "==> Candidate revision $REV (smoke/cutover target; ignore any mount-clear side revision)"
gcloud run services update-traffic "$SERVICE" \
  --region "$REGION" \
  --project "$PROJECT" \
  --update-tags "smoke=${REV}" \
  --quiet

SMOKE_URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format=json | python3 -c '
import json, sys
doc = json.load(sys.stdin)
for item in doc.get("status", {}).get("traffic", []):
    if item.get("tag") == "smoke" and item.get("url"):
        print(item["url"])
        break
')"

if [[ -z "$SMOKE_URL" ]]; then
  echo "Could not resolve smoke tag URL. Traffic stays on ${PREV:-previous revision}."
  exit 1
fi

if ! bash scripts/smoke_live.sh "$SMOKE_URL"; then
  echo "Smoke failed. Traffic stays on ${PREV:-previous revision}."
  gcloud run services update-traffic "$SERVICE" \
    --region "$REGION" \
    --project "$PROJECT" \
    --remove-tags smoke \
    --quiet || true
  exit 1
fi

gcloud run services update-traffic "$SERVICE" \
  --region "$REGION" \
  --project "$PROJECT" \
  --to-revisions "${REV}=100" \
  --remove-tags smoke \
  --quiet

echo "==> Service URL:"
gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.url)'
