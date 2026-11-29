#!/usr/bin/env bash
# Migrates the database, then deploys the service.
#   scripts/deploy/deploy.sh test               (IMAGE=... or IMAGE_TAG=... to choose)
# 1. The migration job MIGRATE_JOB (same image, `python -m migrate`, through the Cloud SQL
#    connector, the DB password from its pinned secret, no retries) is created or updated,
#    run, and waited for: a failure stops here and nothing is deployed.
# 2. The service is deployed with the runtime account, the Cloud SQL instance attached,
#    EVERY non-secret setting from an env-vars file (the environment is replaced as a whole),
#    the secrets as pinned --set-secrets references, /health as startup and liveness probe,
#    and public invocation (the API authenticates every caller itself with Entra ID).
# 3. The new revision receives 100% of the traffic.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"
require ENTRA_CLIENT_ID
image="$(image_uri)"
note "image ${image}"

step "The data catalog asked for team membership"
catalog_url="${CATALOG_URL}"
if [[ -z "${catalog_url}" ]]; then
  require CATALOG_SERVICE
  catalog_url="$(read_value "<URL of ${CATALOG_SERVICE}>" gcloud run services describe \
    "${CATALOG_SERVICE}" --region="${REGION}" --project="${PROJECT_ID}" \
    --format='value(status.url)')"
  [[ -n "${catalog_url}" ]] || die "no URL for the catalog service ${CATALOG_SERVICE}: set CATALOG_URL"
fi
note "${catalog_url} (key: secret ${SECRET_CATALOG_SERVICE_KEY}:${SECRET_CATALOG_SERVICE_KEY_VERSION})"

mapfile -t database < <(database_env)

step "Create or update the migration job ${MIGRATE_JOB}"
job_env="$(temp_file)"
write_env_file "${job_env}" "${database[@]}"
run gcloud run jobs deploy "${MIGRATE_JOB}" --image="${image}" --region="${REGION}" \
  --project="${PROJECT_ID}" --service-account="${SERVICE_ACCOUNT_EMAIL}" \
  --set-cloudsql-instances="${SQL_INSTANCE}" --env-vars-file="${job_env}" \
  --set-secrets="TAXONOMY_DB_PASSWORD=${SECRET_DB_PASSWORD}:${SECRET_DB_PASSWORD_VERSION}" \
  --command=python --args=-m,migrate --tasks=1 --max-retries=0 --task-timeout=10m

step "Migrate ${DB_NAME} to head and wait (a failure stops here: nothing is deployed)"
run gcloud run jobs execute "${MIGRATE_JOB}" --region="${REGION}" --project="${PROJECT_ID}" --wait

step "Deploy ${SERVICE} (${MIN_INSTANCES} to ${MAX_INSTANCES} instances, ${MEMORY})"
service_env="$(temp_file)"
write_env_file "${service_env}" \
  "TAXONOMY_AUTH_MODE=entra" \
  "TAXONOMY_ENTRA_TENANT_ID=${ENTRA_TENANT_ID}" \
  "TAXONOMY_ENTRA_CLIENT_ID=${ENTRA_CLIENT_ID}" \
  "TAXONOMY_ENTRA_REQUIRED_SCOPE=${ENTRA_REQUIRED_SCOPE}" \
  "TAXONOMY_CORS_ALLOWED_ORIGINS=${CORS_ALLOWED_ORIGINS:-}" \
  "TAXONOMY_MEMBERSHIP_PROVIDER=catalog" \
  "TAXONOMY_CATALOG_URL=${catalog_url}" \
  "TAXONOMY_CATALOG_TIMEOUT_SECONDS=${CATALOG_TIMEOUT_SECONDS}" \
  "${database[@]}"
run gcloud run deploy "${SERVICE}" --image="${image}" --region="${REGION}" \
  --project="${PROJECT_ID}" --service-account="${SERVICE_ACCOUNT_EMAIL}" \
  --add-cloudsql-instances="${SQL_INSTANCE}" \
  --min-instances="${MIN_INSTANCES}" --max-instances="${MAX_INSTANCES}" --memory="${MEMORY}" \
  --port=8080 --ingress=all --allow-unauthenticated \
  --env-vars-file="${service_env}" --set-secrets="$(app_secrets)" \
  --startup-probe=httpGet.path=/health,initialDelaySeconds=0,timeoutSeconds=3,periodSeconds=5,failureThreshold=24 \
  --liveness-probe=httpGet.path=/health,timeoutSeconds=3,periodSeconds=30,failureThreshold=3

step "Send 100% of the traffic to the new revision"
run gcloud run services update-traffic "${SERVICE}" --to-latest --region="${REGION}" \
  --project="${PROJECT_ID}"

step "Done. Next: scripts/deploy/smoke.sh ${ENVIRONMENT}"
