#!/usr/bin/env bash
# Step 1 (once per environment): the Google Cloud resources of the taxonomy service.
#   scripts/deploy/provision.sh test            (DRY_RUN=1 prints everything, runs nothing)
# Idempotent: anything that exists is kept as it is. Creates the Artifact Registry
# repository, the runtime service account (Cloud SQL client on the project, secret accessor
# on its own secrets only), the database and its user on the EXISTING Cloud SQL instance, and
# the Secret Manager secrets EMPTY. It never sets a secret value nor a database password:
# the operator does both in their own shell (README, "Making it work in test").
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"

step "Artifact Registry repository ${REGISTRY} (Docker)"
if exists gcloud artifacts repositories describe "${ARTIFACT_REPOSITORY}" \
  --location="${REGION}" --project="${PROJECT_ID}"; then
  note "exists: kept"
else
  run gcloud artifacts repositories create "${ARTIFACT_REPOSITORY}" --repository-format=docker \
    --location="${REGION}" --description="taxonomy-service images" --project="${PROJECT_ID}"
fi

step "Runtime service account ${SERVICE_ACCOUNT_EMAIL}"
if exists gcloud iam service-accounts describe "${SERVICE_ACCOUNT_EMAIL}" --project="${PROJECT_ID}"; then
  note "exists: kept"
else
  run gcloud iam service-accounts create "${RUNTIME_SERVICE_ACCOUNT}" \
    --display-name="taxonomy-service ${ENVIRONMENT} runtime" --project="${PROJECT_ID}"
fi

step "Project role of the runtime account: Cloud SQL client (the Python connector)"
run gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SERVICE_ACCOUNT_EMAIL}" --role=roles/cloudsql.client \
  --condition=None --quiet --format=none

step "Database ${DB_NAME} on the existing instance ${SQL_INSTANCE}"
if exists gcloud sql databases describe "${DB_NAME}" --instance="${INSTANCE_ID}" \
  --project="${PROJECT_ID}"; then
  note "exists: kept"
else
  run gcloud sql databases create "${DB_NAME}" --instance="${INSTANCE_ID}" --project="${PROJECT_ID}"
fi

step "Database user ${DB_USER} (created WITHOUT a password: the operator sets it)"
users="$(read_value "" gcloud sql users list --instance="${INSTANCE_ID}" \
  --project="${PROJECT_ID}" --format='value(name)')"
if grep -qx "${DB_USER}" <<<"${users}"; then
  note "exists: kept (its password is not touched)"
else
  run gcloud sql users create "${DB_USER}" --instance="${INSTANCE_ID}" --type=BUILT_IN \
    --project="${PROJECT_ID}"
fi

step "Secrets (created empty; an existing secret and its versions are kept untouched)"
for secret in "${SECRET_DB_PASSWORD}" "${SECRET_CATALOG_SERVICE_KEY}" "${SECRET_SERVICE_READ_KEY}"; do
  if exists gcloud secrets describe "${secret}" --project="${PROJECT_ID}"; then
    note "${secret} exists: kept"
  else
    run gcloud secrets create "${secret}" --replication-policy=automatic \
      --labels="service=taxonomy-service,environment=${ENVIRONMENT}" --project="${PROJECT_ID}"
  fi
  step "The runtime account reads ${secret} (and only the secrets of this service)"
  run gcloud secrets add-iam-policy-binding "${secret}" \
    --member="serviceAccount:${SERVICE_ACCOUNT_EMAIL}" \
    --role=roles/secretmanager.secretAccessor --project="${PROJECT_ID}" --format=none
done

step "Done. Next, in YOUR shell: set the secret values (README, \"Making it work in test\"), then scripts/deploy/build.sh ${ENVIRONMENT}"
