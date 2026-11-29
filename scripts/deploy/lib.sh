# shellcheck shell=bash
# Shared by every scripts/deploy/*.sh. Sourced, never run.
#
# Conventions:
#   - the first argument of every script is the environment (a file config/<env>.env);
#   - DRY_RUN=1 prints every command exactly and runs none (read-only checks are printed and
#     assumed negative, so a dry run shows the full "create" path);
#   - a step announces its purpose before its commands; no secret value is ever read, shown
#     or set by these scripts (the operator sets secret values in their own shell).
# Overrides: IMAGE (full image URI), IMAGE_TAG (tag only), DEPLOY_CONFIG_DIR (tests).

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(git -C "${DEPLOY_DIR}" rev-parse --show-toplevel)"
CONFIG_DIR="${DEPLOY_CONFIG_DIR:-${DEPLOY_DIR}/config}"
DRY_RUN="${DRY_RUN:-0}"
# Fixed length: a commit always gets the same tag.
TAG_LENGTH=12

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

step() {
  printf '\n==> %s\n' "$*"
}

note() {
  printf '    %s\n' "$*"
}

_quoted() {
  local arg="$1"
  if [[ "${arg}" =~ ^[A-Za-z0-9_./:=,@%+-]+$ ]]; then
    printf '%s' "${arg}"
  else
    printf '%s' "${arg@Q}"
  fi
}

_show() {
  local prefix="$1"
  shift
  printf '    %s' "${prefix}"
  local arg
  for arg in "$@"; do
    printf ' '
    _quoted "${arg}"
  done
  printf '\n'
}

is_dry_run() {
  [[ "${DRY_RUN}" == "1" ]]
}

# Runs a command that changes something; printed first, skipped in a dry run.
run() {
  _show '$' "$@"
  is_dry_run && return 0
  "$@"
}

# A read-only check: true when the command succeeds. Printed; in a dry run assumed false.
exists() {
  _show '?' "$@"
  if is_dry_run; then
    note '(dry run: assumed absent)'
    return 1
  fi
  "$@" >/dev/null 2>&1
}

# Prints a command's output (a read). In a dry run the command is shown and the placeholder
# printed instead.
read_value() {
  local placeholder="$1"
  shift
  if is_dry_run; then
    _show '?' "$@" >&2
    printf '%s' "${placeholder}"
    return 0
  fi
  "$@"
}

# require NAME...: each named configuration value is set (else the operator must fill it).
require() {
  local name
  for name in "$@"; do
    [[ -n "${!name:-}" ]] ||
      die "${CONFIG_FILE}: ${name} is empty (OPERATOR MUST SET it before running $(basename "$0"))"
  done
}

load_environment() {
  local environment="${1:-}"
  [[ -n "${environment}" ]] || die "the first argument must be the environment, e.g. test"
  [[ "${environment}" =~ ^[a-z0-9-]+$ ]] || die "not an environment name: '${environment}'"
  CONFIG_FILE="${CONFIG_DIR}/${environment}.env"
  [[ -f "${CONFIG_FILE}" ]] || die "no configuration ${CONFIG_FILE} for environment '${environment}'"
  # shellcheck source=/dev/null
  source "${CONFIG_FILE}"
  [[ "${ENVIRONMENT:-}" == "${environment}" ]] || die "${CONFIG_FILE} describes '${ENVIRONMENT:-}'"
  require PROJECT_ID REGION ARTIFACT_REPOSITORY IMAGE_NAME SQL_INSTANCE SERVICE \
    RUNTIME_SERVICE_ACCOUNT MIGRATE_JOB MIN_INSTANCES MAX_INSTANCES MEMORY DB_NAME DB_USER \
    DB_IP_TYPE SECRET_DB_PASSWORD SECRET_DB_PASSWORD_VERSION SECRET_CATALOG_SERVICE_KEY \
    SECRET_CATALOG_SERVICE_KEY_VERSION SECRET_SERVICE_READ_KEY SECRET_SERVICE_READ_KEY_VERSION \
    ENTRA_TENANT_ID ENTRA_REQUIRED_SCOPE \
    CATALOG_TIMEOUT_SECONDS
  local name
  for name in SECRET_DB_PASSWORD_VERSION SECRET_CATALOG_SERVICE_KEY_VERSION \
    SECRET_SERVICE_READ_KEY_VERSION; do
    [[ "${!name}" =~ ^[0-9]+$ ]] || die "${CONFIG_FILE}: ${name} must be a pinned version number"
  done
  [[ "${SQL_INSTANCE}" =~ ^[^:]+:[^:]+:[^:]+$ ]] ||
    die "${CONFIG_FILE}: SQL_INSTANCE must be a connection name project:region:instance"
  SERVICE_ACCOUNT_EMAIL="${RUNTIME_SERVICE_ACCOUNT}@${PROJECT_ID}.iam.gserviceaccount.com"
  REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/${ARTIFACT_REPOSITORY}"
  INSTANCE_ID="${SQL_INSTANCE##*:}"
  printf 'Environment %s: project %s, region %s, service %s, database %s on %s%s\n' \
    "${ENVIRONMENT}" "${PROJECT_ID}" "${REGION}" "${SERVICE}" "${DB_NAME}" "${SQL_INSTANCE}" \
    "$(is_dry_run && printf ' (DRY RUN: nothing is executed)')"
}

head_tag() {
  git -C "${REPO_ROOT}" rev-parse --short="${TAG_LENGTH}" HEAD
}

# The image every step uses: IMAGE, else REGISTRY/IMAGE_NAME:IMAGE_TAG, else HEAD's tag.
image_uri() {
  if [[ -n "${IMAGE:-}" ]]; then
    printf '%s' "${IMAGE}"
  else
    printf '%s/%s:%s' "${REGISTRY}" "${IMAGE_NAME}" "${IMAGE_TAG:-$(head_tag)}"
  fi
}

# The secret references the service reads (pinned versions). The jobs (migrate, seed) read
# the DB password only.
app_secrets() {
  printf 'TAXONOMY_DB_PASSWORD=%s:%s,TAXONOMY_CATALOG_SERVICE_KEY=%s:%s,TAXONOMY_SERVICE_READ_KEY=%s:%s' \
    "${SECRET_DB_PASSWORD}" "${SECRET_DB_PASSWORD_VERSION}" \
    "${SECRET_CATALOG_SERVICE_KEY}" "${SECRET_CATALOG_SERVICE_KEY_VERSION}" \
    "${SECRET_SERVICE_READ_KEY}" "${SECRET_SERVICE_READ_KEY_VERSION}"
}

_yaml_line() {
  local value="$2"
  printf "%s: '%s'\n" "$1" "${value//\'/\'\'}"
}

# write_env_file FILE NAME=VALUE...: an --env-vars-file (YAML). Never a secret: those are
# --set-secrets references. Printed in full.
write_env_file() {
  local file="$1"
  shift
  local pair
  for pair in "$@"; do
    _yaml_line "${pair%%=*}" "${pair#*=}"
  done >"${file}"
  note "environment file (replaces the whole environment):"
  sed 's/^/      /' "${file}"
}

# The database settings, shared by the migration job and the service.
database_env() {
  printf '%s\n' \
    "TAXONOMY_CLOUDSQL_INSTANCE=${SQL_INSTANCE}" \
    "TAXONOMY_DB_NAME=${DB_NAME}" \
    "TAXONOMY_DB_USER=${DB_USER}" \
    "TAXONOMY_DB_IP_TYPE=${DB_IP_TYPE}"
}

temp_file() {
  local file
  file="$(mktemp "${TMPDIR:-/tmp}/taxonomy-deploy.XXXXXX")"
  _TEMP_FILES+=("${file}")
  printf '%s' "${file}"
}
_TEMP_FILES=()
_cleanup() {
  if ((${#_TEMP_FILES[@]})); then
    rm -f "${_TEMP_FILES[@]}"
  fi
}
trap _cleanup EXIT
