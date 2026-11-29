#!/usr/bin/env bash
# After a deploy: walks the whole governance circuit against the live service, as the user of
# TOKEN, on a fresh taxonomy (a unique slug per run): create, draft, two terms, submit, sign,
# validated, active. Exercises Entra (every call) and the REAL catalog coverage call through
# the membership port (the creation, every term edit, submit and the author's signature ask
# it for OWNER_TEAM_ID/COUNTRY: a token user not covering it is refused 403 at step 1).
#   TOKEN=... OWNER_TEAM_ID=<catalog team uuid> COUNTRY=<ISO alpha-2> scripts/deploy/circuit.sh test
#
# TOKEN: an Entra access token for THIS service (audience ENTRA_CLIENT_ID, scope
# ENTRA_REQUIRED_SCOPE). OWNER_TEAM_ID: a catalog team the token's user is a member of.
# COUNTRY: a country the user covers in that team. The token is never printed nor put on a
# command line (curl reads the header from a private temporary file).
#
# How the code shapes the circuit (the code wins over the original plan):
#   - creating a taxonomy opens its first draft (version 1): step 2 reads that draft, a POST
#     .../drafts would answer 409 (a version is already open);
#   - submitting signs at once for the draft's author when the catalog says they cover the
#     team; the author is the token's user, so with required_signatures=1 the version is
#     already validated after submit, and a second signature by the same user is refused
#     (409: not in validation). Step 5 checks that refusal and that the single signature is
#     the token's user.
# The taxonomy is left in place (validated, active): the API has no delete.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"

missing=()
for name in TOKEN OWNER_TEAM_ID COUNTRY; do
  [[ -n "${!name:-}" ]] || missing+=("${name}")
done
((${#missing[@]} == 0)) || die "missing input(s) in the environment: ${missing[*]}"
uuid_pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
[[ "${OWNER_TEAM_ID}" =~ ${uuid_pattern} ]] || die "OWNER_TEAM_ID is not a UUID"
[[ "${COUNTRY}" =~ ^[A-Z]{2}$ ]] || die "COUNTRY must be an upper-case ISO 3166-1 alpha-2 code"

step "The deployed service ${SERVICE}"
url="$(read_value "<URL of ${SERVICE}>" gcloud run services describe "${SERVICE}" \
  --region="${REGION}" --project="${PROJECT_ID}" --format='value(status.url)')"
[[ -n "${url}" ]] || die "no URL for the Cloud Run service ${SERVICE}"
note "endpoint ${url}"

slug="circuit-$(date +%s)"
note "taxonomy ${slug}, owner team ${OWNER_TEAM_ID}, country ${COUNTRY}"

if is_dry_run; then
  note "(dry run: the requests, all with the bearer token)"
  for request in "POST /taxonomies" "GET /taxonomies/<id>/versions/1" \
    "POST /taxonomies/<id>/versions/1/terms (x2)" "POST /taxonomies/<id>/versions/1/submit" \
    "POST /taxonomies/<id>/versions/1/signatures" "GET /taxonomies/<id>/versions/1/validation" \
    "POST /taxonomies/<id>/active" "GET /taxonomies/<id>" "GET /taxonomies/<id>/active"; do
    note "${request}"
  done
  exit 0
fi

# The bearer header, in a private file (mktemp: mode 0600), removed on exit.
auth_header="$(temp_file)"
printf 'Authorization: Bearer %s\n' "${TOKEN}" >"${auth_header}"
body_file="$(temp_file)"

# call METHOD PATH [JSON]: sets CODE, METHOD, URL; the response body is in body_file.
call() {
  METHOD="$1"
  URL="${url}$2"
  local args=(-sS --max-time 30 -o "${body_file}" -w '%{http_code}' -X "${METHOD}"
    -H @"${auth_header}" -H 'Accept: application/json')
  if (($# > 2)); then
    args+=(-H 'Content-Type: application/json' --data "$3")
  fi
  CODE="$(curl "${args[@]}" "${URL}")" || die "${METHOD} ${URL} failed (no HTTP answer)"
}

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  printf '    %s %s -> %s\n' "${METHOD}" "${URL}" "${CODE}" >&2
  sed 's/^/    /' "${body_file}" >&2
  printf '\n' >&2
  exit 1
}

# expect CODE: the last call answered CODE.
expect() {
  [[ "${CODE}" == "$1" ]] || fail "expected HTTP $1"
  note "${CODE}"
}

# field PATH: a value of the last response, by a dotted path (list indices are numbers);
# empty when absent or null. Never fails: a bad body yields empty, and the assertion fails.
field() {
  python3 - "${body_file}" "$1" <<'PY' 2>/dev/null || true
import json, sys

value = json.load(open(sys.argv[1]))
for part in sys.argv[2].split("."):
    if isinstance(value, list):
        value = value[int(part)] if part.isdigit() and int(part) < len(value) else None
    elif isinstance(value, dict):
        value = value.get(part)
    else:
        value = None
if isinstance(value, bool):
    print("true" if value else "false")
elif isinstance(value, (list, dict)):
    print(len(value))
elif value is not None:
    print(value)
PY
}

# expect_field PATH VALUE
expect_field() {
  local actual
  actual="$(field "$1")"
  [[ "${actual}" == "$2" ]] || fail "expected $1 = '$2', got '${actual}'"
}

# expect_set PATH: present and not null.
expect_set() {
  [[ -n "$(field "$1")" ]] || fail "expected $1 to be set"
}

# The token user's oid, from the token's payload (read, NOT verified: the service verifies;
# this only compares). Empty when the token is not a readable JWT.
token_oid="$(TOKEN="${TOKEN}" python3 - <<'PY' 2>/dev/null || true
import base64, json, os

payload = os.environ["TOKEN"].split(".")[1]
claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
print(claims.get("oid", ""))
PY
)"

step "1. Create the taxonomy ${slug} (POST /taxonomies)"
call POST /taxonomies "$(printf '{"slug":"%s","name":"Circuit check %s","description":"%s","countries":["%s"],"content_owner_team_id":"%s","required_signatures":1}' \
  "${slug}" "${slug}" "Created by scripts/deploy/circuit.sh; safe to ignore." "${COUNTRY}" \
  "${OWNER_TEAM_ID}")"
expect 201
expect_field taxonomy.slug "${slug}"
expect_field taxonomy.countries.0 "${COUNTRY}"
expect_field taxonomy.content_owner_team_id "${OWNER_TEAM_ID,,}"
expect_field taxonomy.required_signatures 1
taxonomy_id="$(field taxonomy.id)"
[[ -n "${taxonomy_id}" ]] || fail "no taxonomy.id"
version="$(field draft.version)"
version_id="$(field draft.id)"
[[ -n "${version}" && -n "${version_id}" ]] || fail "no draft in the answer"
note "taxonomy ${taxonomy_id}, draft version ${version} (${version_id})"
base="/taxonomies/${taxonomy_id}/versions/${version}"

step "2. The draft version ${version} (opened by the creation; GET ${base})"
call GET "${base}"
expect 200
expect_field id "${version_id}"
expect_field status draft
expect_field terms 0
[[ -z "${token_oid}" ]] || expect_field author_oid "${token_oid}"

step "3. Two terms: a group and its child (POST ${base}/terms)"
call POST "${base}/terms" \
  '{"code":"circuit-group","parent_id":null,"position":0,"fields":[{"key":"label","lang":"en","value":"Circuit group"}]}'
expect 201
expect_field code circuit-group
expect_field parent_id ""
group_id="$(field id)"
[[ -n "${group_id}" ]] || fail "no term id"
call POST "${base}/terms" \
  "$(printf '{"code":"circuit-child","parent_id":"%s","position":0,"fields":[{"key":"label","lang":"en","value":"Circuit child"},{"key":"definition","value":"A child of circuit-group."}]}' \
    "${group_id}")"
expect 201
expect_field code circuit-child
expect_field parent_id "${group_id}"
child_id="$(field id)"
note "group ${group_id}, child ${child_id}"

step "4. Submit for validation (POST ${base}/submit; asks the catalog for the coverage)"
call POST "${base}/submit"
expect 200
expect_field stage.role content_owner
expect_field stage.team_id "${OWNER_TEAM_ID,,}"
expect_field stage.countries.0 "${COUNTRY}"
expect_field stage.required_signatures 1
submitted="$(field status)"
note "status ${submitted}"
case "${submitted}" in
  validated) ;; # the author (the token's user) covers the team: signed at once
  in_validation) fail "not signed at submit: the catalog says the token's user does not cover team ${OWNER_TEAM_ID} for ${COUNTRY}" ;;
  *) fail "expected status validated (the author's signature) or in_validation" ;;
esac

step "5. The signature of the token's user (POST ${base}/signatures)"
expect_field stage.signatures 1
[[ -z "${token_oid}" ]] || expect_field stage.signatures.0.signer_oid "${token_oid}"
note "signed by $(field stage.signatures.0.signer_oid) at submit (the author's signature)"
call POST "${base}/signatures"
expect 409
note "a second signature is refused: the version is no longer in validation"

step "6. Validated (GET ${base}/validation)"
call GET "${base}/validation"
expect 200
expect_field status validated
expect_set validated_at
expect_field stage.signatures 1

step "7. Set the active version (POST /taxonomies/${taxonomy_id}/active)"
call POST "/taxonomies/${taxonomy_id}/active" "$(printf '{"version":%s}' "${version}")"
expect 200
expect_field active_version_id "${version_id}"

step "8. The active version (GET /taxonomies/${taxonomy_id} and .../active)"
call GET "/taxonomies/${taxonomy_id}"
expect 200
expect_field active_version_id "${version_id}"
call GET "/taxonomies/${taxonomy_id}/active"
expect 200
expect_field id "${version_id}"
expect_field version "${version}"
expect_field status validated
expect_field terms 1
expect_field terms.0.id "${group_id}"
expect_field terms.0.children.0.id "${child_id}"

step "Circuit check PASSED (${url})"
