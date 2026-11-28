#!/usr/bin/env bash
# Builds the image ONCE with Cloud Build and pushes it to Artifact Registry, tagged with
# HEAD's short commit (12 characters).
#   scripts/deploy/build.sh test
# Refuses a working tree with uncommitted or untracked changes (the tag must name exactly
# what is built). A tag already in the registry is reused, never rebuilt. The upload is
# filtered by .gcloudignore.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_environment "${1:-}"

step "Check the working tree is clean (the tag must name exactly what is built)"
if [[ -n "$(git -C "${REPO_ROOT}" status --porcelain)" ]]; then
  git -C "${REPO_ROOT}" status --short >&2
  die "the working tree has uncommitted or untracked changes: commit or remove them first"
fi
unset IMAGE IMAGE_TAG
image="$(image_uri)"
note "image ${image}"

step "Build and push ${image} with Cloud Build unless the registry already holds that tag"
if exists gcloud artifacts docker images describe "${image}" --project="${PROJECT_ID}"; then
  note "already in the registry: reused, not rebuilt"
else
  run gcloud builds submit "${REPO_ROOT}" --tag="${image}" --project="${PROJECT_ID}"
fi

step "Done. Next: scripts/deploy/deploy.sh ${ENVIRONMENT}"
