#!/usr/bin/env bash
# Deploy (or update) everything on Google Cloud. Safe to run again after changes.
#
#   ./deploy.sh
#
# Needs: gcloud CLI logged in (gcloud auth login), a filled-in .env, and roborock_user_data.json.
set -euo pipefail
export CLOUDSDK_CORE_DISABLE_PROMPTS=1   # never stop to ask yes/no questions
cd "$(dirname "$0")"

[[ -f .env ]] || { echo "Missing .env - copy .env.example and fill it in."; exit 1; }
[[ -f roborock_user_data.json ]] || { echo "Missing roborock_user_data.json - run scripts/roborock_setup.py first."; exit 1; }
set -a; source .env; set +a

: "${GCP_PROJECT:?set GCP_PROJECT in .env}"
: "${WEB_PASSWORD:?set WEB_PASSWORD in .env}"
GCP_REGION="${GCP_REGION:-us-east1}"
SERVICE=robot-vacuum
TOPIC=robot-vacuum-gmail
gcloud config set project "$GCP_PROJECT" >/dev/null

BILLING_ACCOUNT="$(gcloud billing projects describe "$GCP_PROJECT" --format='value(billingAccountName)' 2>/dev/null || true)"
if [[ -z "$BILLING_ACCOUNT" ]]; then
  echo "This project isn't linked to your billing account (the free trial) yet."
  echo "Open https://console.cloud.google.com/billing/linkedaccount?project=$GCP_PROJECT"
  echo "tap 'Link a billing account', choose your trial account, then run this again."
  exit 1
fi

echo "==> Turning on the Google Cloud services we use (takes a minute)"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com pubsub.googleapis.com cloudscheduler.googleapis.com gmail.googleapis.com \
  billingbudgets.googleapis.com

echo "==> Making sure you get an email if the cost ever goes over \$1"
if ! gcloud billing budgets list --billing-account="${BILLING_ACCOUNT#billingAccounts/}" \
     --format='value(displayName)' 2>/dev/null | grep -qx robot-vacuum; then
  gcloud billing budgets create --billing-account="${BILLING_ACCOUNT#billingAccounts/}" \
    --display-name=robot-vacuum --budget-amount=1USD \
    --threshold-rule=percent=0.5 --threshold-rule=percent=1.0 >/dev/null \
    || echo "   (Couldn't create the \$1 alert automatically - we can add it by hand later.)"
fi

# Store a secret; only adds a new version when the value changed.
put_secret() {
  local name="$1" value="$2"
  [[ -n "$value" ]] || value="-"   # Secret Manager won't store empty values
  if ! gcloud secrets describe "$name" >/dev/null 2>&1; then
    printf '%s' "$value" | gcloud secrets create "$name" --replication-policy=automatic --data-file=- >/dev/null
  elif [[ "$(gcloud secrets versions access latest --secret="$name")" != "$value" ]]; then
    printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
  fi
}
# Keep these generated secrets stable across deploys.
existing() { gcloud secrets versions access latest --secret="$1" 2>/dev/null || true; }
SESSION_SECRET="$(existing robot-session-secret)"; SESSION_SECRET="${SESSION_SECRET:-$(openssl rand -hex 32)}"
TASK_TOKEN="$(existing robot-task-token)"; TASK_TOKEN="${TASK_TOKEN:-$(openssl rand -hex 24)}"

echo "==> Saving secrets"
put_secret robot-roborock-user-data "$(cat roborock_user_data.json)"
put_secret robot-web-password "$WEB_PASSWORD"
put_secret robot-session-secret "$SESSION_SECRET"
put_secret robot-task-token "$TASK_TOKEN"
put_secret robot-gmail-client-secret "${GMAIL_CLIENT_SECRET:-}"
put_secret robot-gmail-refresh-token "${GMAIL_REFRESH_TOKEN:-}"

PROJECT_NUMBER="$(gcloud projects describe "$GCP_PROJECT" --format='value(projectNumber)')"
RUNTIME_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
# Newer projects build with this account, so it needs permission to build.
gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member="serviceAccount:$RUNTIME_SA" \
  --role=roles/run.builder --condition=None >/dev/null 2>&1 || true
for s in robot-roborock-user-data robot-web-password robot-session-secret robot-task-token \
         robot-gmail-client-secret robot-gmail-refresh-token; do
  gcloud secrets add-iam-policy-binding "$s" --member="serviceAccount:$RUNTIME_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

TOPIC_PATH="projects/$GCP_PROJECT/topics/$TOPIC"
echo "==> Building and deploying (takes a few minutes the first time)"
# "^|^" makes gcloud split on | instead of commas (ALLOWED_NUMBERS and ROOM_NAMES contain commas, emails contain @).
ENV_VARS="^|^ROBOROCK_EMAIL=${ROBOROCK_EMAIL:-}|ROBOROCK_DEVICE_NAME=${ROBOROCK_DEVICE_NAME:-}|GMAIL_CLIENT_ID=${GMAIL_CLIENT_ID:-}|GMAIL_PUBSUB_TOPIC=$TOPIC_PATH|ALLOWED_NUMBERS=${ALLOWED_NUMBERS:-}|ROOM_NAMES=${ROOM_NAMES:-}"
gcloud run deploy "$SERVICE" --source . --region "$GCP_REGION" --quiet \
  --allow-unauthenticated --min-instances 0 --max-instances 1 --concurrency 20 \
  --memory 512Mi --cpu 1 --timeout 120 \
  --set-env-vars "$ENV_VARS" \
  --set-secrets "ROBOROCK_USER_DATA=robot-roborock-user-data:latest,WEB_PASSWORD=robot-web-password:latest,SESSION_SECRET=robot-session-secret:latest,TASK_TOKEN=robot-task-token:latest,GMAIL_CLIENT_SECRET=robot-gmail-client-secret:latest,GMAIL_REFRESH_TOKEN=robot-gmail-refresh-token:latest"

URL="$(gcloud run services describe "$SERVICE" --region "$GCP_REGION" --format='value(status.url)')"

# Keep only the 2 newest builds so storage stays inside the free allowance.
CLEANUP="$(mktemp)"
cat > "$CLEANUP" <<'JSON'
[{"name": "keep-newest", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 2}},
 {"name": "delete-old", "action": {"type": "Delete"}, "condition": {"olderThan": "1d"}}]
JSON
gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy --location "$GCP_REGION" \
  --policy="$CLEANUP" --no-dry-run >/dev/null 2>&1 || true
rm -f "$CLEANUP"

if [[ -n "${GMAIL_REFRESH_TOKEN:-}" && -n "${ALLOWED_NUMBERS:-}" ]]; then
  echo "==> Setting up texting (Gmail -> Pub/Sub -> app)"
  gcloud pubsub topics describe "$TOPIC" >/dev/null 2>&1 || gcloud pubsub topics create "$TOPIC"
  gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
    --member=serviceAccount:gmail-api-push@system.gserviceaccount.com --role=roles/pubsub.publisher >/dev/null
  PUSH_URL="$URL/tasks/gmail-push?token=$TASK_TOKEN"
  if gcloud pubsub subscriptions describe "$TOPIC-push" >/dev/null 2>&1; then
    gcloud pubsub subscriptions update "$TOPIC-push" --push-endpoint="$PUSH_URL" --ack-deadline=120 >/dev/null
  else
    gcloud pubsub subscriptions create "$TOPIC-push" --topic="$TOPIC" --push-endpoint="$PUSH_URL" \
      --ack-deadline=120 --message-retention-duration=10m >/dev/null
  fi

  # Gmail stops notifying after 7 days unless renewed: renew daily (also sweeps up any missed texts).
  RENEW_URL="$URL/tasks/renew?token=$TASK_TOKEN"
  if gcloud scheduler jobs describe robot-renew --location "$GCP_REGION" >/dev/null 2>&1; then
    gcloud scheduler jobs update http robot-renew --location "$GCP_REGION" --schedule="17 4 * * *" \
      --uri="$RENEW_URL" --http-method=POST >/dev/null
  else
    gcloud scheduler jobs create http robot-renew --location "$GCP_REGION" --schedule="17 4 * * *" \
      --uri="$RENEW_URL" --http-method=POST >/dev/null
  fi
  echo "==> Starting the Gmail watch now"
  curl -fsS -X POST "$RENEW_URL" && echo
fi

echo
echo "Done. Her page: $URL"
