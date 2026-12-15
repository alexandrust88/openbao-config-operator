#!/usr/bin/env bash
# Keep the operator's source inventory separate from test tools and generated release files.
set -euo pipefail
out=${1:?output directory}
digest=${2:?OCI index digest}
root=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cp "$root/go.mod" "$root/go.sum" "$tmp/"
"${SYFT:-syft}" scan "dir:$tmp" --source-name openbao-config-operator --source-version "$(git -C "$root" rev-parse HEAD)" \
  --quiet --output "spdx-json=$out/source.spdx.json" --output "cyclonedx-json=$out/source.cdx.json"
jq -e '.packages | length > 1' "$out/source.spdx.json" >/dev/null
jq -e '.components | length > 1' "$out/source.cdx.json" >/dev/null
(cd "$root" && shasum -a 256 Dockerfile .dockerignore go.mod go.sum) |
  jq -Rn --arg revision "$(git -C "$root" rev-parse HEAD)" --arg image "$digest" \
    --arg builder "${RELEASE_BUILDER:-${BUILDKIT_IMAGE:-external}}" --arg rebuilt "${REPRODUCED_DIGEST:-}" \
    --arg bases "$(awk 'toupper($1)=="FROM" {for(i=2;i<=NF;i++) if($i ~ /@sha256:/) print $i}' "$root/Dockerfile")" \
    '{revision:$revision, image:$image, buildkit:$builder, baseImages:($bases | split("\n")),
      independentRebuild:(if $rebuilt == "" then null else $rebuilt end),
      files:[inputs | capture("^(?<sha256>[a-f0-9]{64})  (?<path>.+)$")]}' > "$out/build-inputs.json"
jq -e '(.files|length)==4 and (.baseImages|length)==2 and
  (.independentRebuild == null or .independentRebuild == .image)' "$out/build-inputs.json" >/dev/null
