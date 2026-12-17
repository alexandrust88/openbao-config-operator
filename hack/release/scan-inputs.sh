#!/usr/bin/env bash
# Keep the signed reference release intact. Only PRs scan locally built candidate images.
set -euo pipefail
out=${RUNNER_TEMP:?}/rescan
mkdir "$out"
if [[ ${GITHUB_EVENT_NAME:?} != pull_request ]]; then
  cp "$RUNNER_TEMP"/published/sbom-{amd64,arm64}.spdx.json "$out/"
  exit 0
fi

archive=$out/image.tar
trap 'rm -f "$archive"' EXIT
for arch in amd64 arm64; do
  echo "Building vulnerability scan input for $GITHUB_SHA (linux/$arch)"
  docker buildx build --platform "linux/$arch" --provenance=false --sbom=false \
    --build-arg "COMMIT=$GITHUB_SHA" --build-arg "VERSION=pr-$GITHUB_SHA" \
    --output "type=docker,dest=$archive" .
  sbom="$out/sbom-$arch.spdx.json"
  syft scan "docker-archive:$archive" --quiet --source-name openbao-config-operator \
    --source-version "$GITHUB_SHA" --output "spdx-json=$sbom"
  jq -e 'any(.packages[]; .name == "stdlib")' "$sbom" >/dev/null
  rm -f "$archive"
done
