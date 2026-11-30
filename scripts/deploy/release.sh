#!/usr/bin/env bash
# One release in one command: the existing steps, in order, stopping at the first failure.
#   scripts/deploy/release.sh test
# 1. build.sh <env>   build and push the image tagged with HEAD's commit (reused if present)
# 2. deploy.sh <env>  migrate the database, deploy that image, route all traffic to it
# 3. smoke.sh <env>   check the deployed service answers as it must
# Only orchestrates: each step is the script itself, run with the same environment (and the
# same DRY_RUN, IMAGE, IMAGE_TAG, ... as exported here). A step that fails stops the release:
# the steps after it do not run, and its exit status is the release's.
# One-off setup stays out of a release: run provision.sh before the first one, and seed.sh
# when a taxonomy must be entered.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEPS=(build deploy smoke)

if [[ $# -ne 1 || -z "${1}" ]]; then
  printf 'ERROR: usage: %s <environment>, e.g. test\n' "$0" >&2
  exit 2
fi
environment="$1"

for i in "${!STEPS[@]}"; do
  step="${STEPS[$i]}"
  printf '\n==================== release %s: step %d/%d: %s.sh %s ====================\n' \
    "${environment}" "$((i + 1))" "${#STEPS[@]}" "${step}" "${environment}"
  status=0
  bash "${HERE}/${step}.sh" "${environment}" || status=$?
  if ((status != 0)); then
    not_run=("${STEPS[@]:i+1}")
    {
      printf '\nERROR: release %s: %s.sh failed (exit %d); the release stopped there.\n' \
        "${environment}" "${step}" "${status}"
      if ((${#not_run[@]} > 0)); then
        printf 'ERROR: not run: %s\n' "$(printf '%s.sh ' "${not_run[@]}")"
      fi
    } >&2
    exit "${status}"
  fi
done

printf '\n==================== release %s: done (build, deploy, smoke) ====================\n' \
  "${environment}"
