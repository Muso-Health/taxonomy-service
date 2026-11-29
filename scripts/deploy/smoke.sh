#!/usr/bin/env bash
# After a deploy: GET /health must answer 200 {"status": "ok"}, a write without a token 401,
# and a /service read without the X-Api-Key 401. Prints the endpoint and the deployed catalog settings (the catalog URL, the secrets
# referenced: names and versions, never values).
#   scripts/deploy/smoke.sh test
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"
# Any id: without the key the answer is 401 before the taxonomy is looked up.
SERVICE_READ="/service/taxonomies/00000000-0000-4000-8000-000000000000/active"

step "The deployed service ${SERVICE}"
described="$(read_value '{}' gcloud run services describe "${SERVICE}" --region="${REGION}" \
  --project="${PROJECT_ID}" --format=json)"
url="$(read_value "<URL of ${SERVICE}>" gcloud run services describe "${SERVICE}" \
  --region="${REGION}" --project="${PROJECT_ID}" --format='value(status.url)')"
note "endpoint ${url}"
python3 - "${described}" <<'PY'
import json, sys

service = json.loads(sys.argv[1] or "{}")
containers = service.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
env = containers[0].get("env", []) if containers else []
plain = {e["name"]: e.get("value") for e in env if "value" in e}
secrets = {
    e["name"]: e["valueFrom"]["secretKeyRef"]
    for e in env
    if "valueFrom" in e and "secretKeyRef" in e["valueFrom"]
}
for name in ("TAXONOMY_AUTH_MODE", "TAXONOMY_MEMBERSHIP_PROVIDER", "TAXONOMY_CATALOG_URL",
             "TAXONOMY_CATALOG_TIMEOUT_SECONDS", "TAXONOMY_CLOUDSQL_INSTANCE", "TAXONOMY_DB_NAME",
             "TAXONOMY_CORS_ALLOWED_ORIGINS"):
    print(f"    {name} = {plain.get(name, '<not set>')}")
for name, ref in sorted(secrets.items()):
    print(f"    {name} <- secret {ref.get('name')}:{ref.get('key')}")
PY

if is_dry_run; then
  _show '$' curl -sS --max-time 20 -o /dev/null -w '%{http_code}' "${url}/health"
  _show '$' curl -sS --max-time 20 -o /dev/null -w '%{http_code}' -X POST \
    -H 'Content-Type: application/json' --data '{}' "${url}/taxonomies"
  _show '$' curl -sS --max-time 20 -o /dev/null -w '%{http_code}' "${url}${SERVICE_READ}"
  exit 0
fi

step "GET ${url}/health"
body_file="$(temp_file)"
code="$(curl -sS --max-time 20 -o "${body_file}" -w '%{http_code}' "${url}/health")" ||
  die "GET ${url}/health failed"
note "${code} $(cat "${body_file}")"
[[ "${code}" == "200" ]] || die "GET /health answered ${code}, expected 200"
grep -q '"status":"ok"' "${body_file}" || die "GET /health did not report status ok"

step "POST ${url}/taxonomies without a token"
code="$(curl -sS --max-time 20 -o /dev/null -w '%{http_code}' -X POST \
  -H 'Content-Type: application/json' --data '{}' "${url}/taxonomies")" ||
  die "POST ${url}/taxonomies failed"
note "${code}"
[[ "${code}" == "401" ]] || die "a write without a token answered ${code}, expected 401"

step "GET ${url}${SERVICE_READ} without the X-Api-Key"
code="$(curl -sS --max-time 20 -o /dev/null -w '%{http_code}' "${url}${SERVICE_READ}")" ||
  die "GET ${url}${SERVICE_READ} failed"
note "${code}"
[[ "${code}" == "401" ]] || die "a service read without the key answered ${code}, expected 401"

step "Smoke check of ${SERVICE} PASSED (${url})"
