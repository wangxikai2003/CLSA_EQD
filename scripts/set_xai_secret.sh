#!/usr/bin/env bash
# Create/update Secret Manager secret clsa-eqd-xai-api-key from env XAI_API_KEY.
# Never paste the key into chat — export it locally, then run this script.
set -euo pipefail
PROJECT="${PROJECT:-gen-lang-client-0215204802}"
SECRET_NAME="${SECRET_NAME:-clsa-eqd-xai-api-key}"

if [[ -z "${XAI_API_KEY:-}" ]]; then
  echo "Export XAI_API_KEY first (from https://console.x.ai), then re-run." >&2
  exit 1
fi

export PATH="${HOME}/google-cloud-sdk-install/google-cloud-sdk/bin:${PATH}"

if ! gcloud secrets describe "$SECRET_NAME" --project="$PROJECT" >/dev/null 2>&1; then
  printf '%s' "$XAI_API_KEY" | gcloud secrets create "$SECRET_NAME" \
    --project="$PROJECT" --data-file=- --replication-policy=automatic
  echo "Created secret $SECRET_NAME"
else
  printf '%s' "$XAI_API_KEY" | gcloud secrets versions add "$SECRET_NAME" \
    --project="$PROJECT" --data-file=-
  echo "Added new version to $SECRET_NAME"
fi

echo "Bind on Cloud Run (example):"
echo "  gcloud run services update exotic-option-architect-peter-xikaiwang \\"
echo "    --region=us-west1 --project=$PROJECT \\"
echo "    --update-secrets=XAI_API_KEY=${SECRET_NAME}:latest \\"
echo "    --update-env-vars=AGENT_MODEL_NAME=grok-4.7,INDEXER_MODEL_NAME=grok-4.3,EMBEDDING_MODEL_NAME=v1,EMBEDDING_DIMS=768"
