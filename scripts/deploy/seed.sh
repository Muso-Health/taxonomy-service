#!/usr/bin/env bash
# Seeds the community-feedback-categories taxonomy into the environment's database as an
# already validated, active version 1. Idempotent: a taxonomy with its slug already there is
# left untouched (reported "already present").
#   scripts/deploy/seed.sh test                 (IMAGE=... or IMAGE_TAG=... to choose)
# Run after deploy.sh: the database must be at the head migration (0004 lets the group and
# the category "other" share their code).
#
# The same mechanism as the migration in deploy.sh: a Cloud Run job SEED_JOB on the same
# image (`python -m seed <file>`), the same runtime account, the Cloud SQL instance through
# the connector, the same database settings and the DB password from its pinned secret, no
# retries. The image holds the seed file committed at its tag (/app/seed/, from
# scripts/deploy/seed/): build the image of the commit to seed.
# The outcome line ("SEED ...") is read back from the execution's logs.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"
require SEED_JOB
SEED_FILE="community-feedback-categories.json"
image="$(image_uri)"
note "image ${image}"

step "The seed file ${SEED_FILE}"
local_file="${DEPLOY_DIR}/seed/${SEED_FILE}"
[[ -f "${local_file}" ]] || die "no seed file ${local_file}"
python3 - "${local_file}" <<'PY' || die "${local_file} is not a seed file (see above)"
import json, sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
groups = data["groups"]
print(f"    {data['slug']}: {len(groups)} groups, "
      f"{sum(len(g['categories']) for g in groups)} categories, countries {data['countries']}")
PY
note "the job reads the copy in the image: /app/seed/${SEED_FILE}"

mapfile -t database < <(database_env)

step "Create or update the seed job ${SEED_JOB}"
job_env="$(temp_file)"
write_env_file "${job_env}" "${database[@]}"
run gcloud run jobs deploy "${SEED_JOB}" --image="${image}" --region="${REGION}" \
  --project="${PROJECT_ID}" --service-account="${SERVICE_ACCOUNT_EMAIL}" \
  --set-cloudsql-instances="${SQL_INSTANCE}" --env-vars-file="${job_env}" \
  --set-secrets="TAXONOMY_DB_PASSWORD=${SECRET_DB_PASSWORD}:${SECRET_DB_PASSWORD_VERSION}" \
  --command=python --args="-m,seed,/app/seed/${SEED_FILE}" --tasks=1 --max-retries=0 \
  --task-timeout=10m

step "Seed ${DB_NAME} and wait (a failure writes nothing)"
execute=(gcloud run jobs execute "${SEED_JOB}" --region="${REGION}" --project="${PROJECT_ID}"
  --wait --format='value(metadata.name)')
_show '$' "${execute[@]}"
if is_dry_run; then
  step "Done (dry run). The outcome would be read from the execution's logs."
  exit 0
fi
execution="$("${execute[@]}")" || die "the seed job ${SEED_JOB} failed: see its execution logs"
note "execution ${execution}"

step "The outcome (from the logs of ${execution})"
filter="resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"${SEED_JOB}\""
filter+=" AND labels.\"run.googleapis.com/execution_name\"=\"${execution}\""
filter+=" AND textPayload:\"SEED \""
outcome=""
for _ in 1 2 3 4 5 6; do
  outcome="$(gcloud logging read "${filter}" --project="${PROJECT_ID}" --freshness=1h \
    --limit=1 --format='value(textPayload)' 2>/dev/null || true)"
  [[ -n "${outcome}" ]] && break
  sleep 5
done
if [[ -n "${outcome}" ]]; then
  note "${outcome}"
else
  note "the job succeeded, but its outcome line is not in the logs yet; read it with:"
  _show '$' gcloud logging read "${filter}" --project="${PROJECT_ID}" --freshness=1h \
    --format='value(textPayload)'
fi

step "Done. ${SEED_JOB} succeeded"
