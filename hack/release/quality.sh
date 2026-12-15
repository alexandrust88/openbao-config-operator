#!/usr/bin/env bash
set -euo pipefail
assets=${1:?release directory}
tools=${QUALITY_TOOLS:?scanner directory}
vex=hack/release/vex.openvex.json
jq -e '.["@context"] == "https://openvex.dev/ns/v0.2.0" and (.statements | type == "array") and
  all(.statements[]; (.products | length > 0) and
    (.status == "affected" or .status == "not_affected" or .status == "fixed" or .status == "under_investigation")
    and (.status != "not_affected" or (.justification // .impact_statement | length > 0))
    and (.status != "affected" or (.action_statement | length > 0)))' "$vex" >/dev/null
"$tools/vexctl" merge "$vex" | jq -e --slurpfile original "$vex" \
  '(.statements|length) == ($original[0].statements|length)' >/dev/null
inventories=(chart sbom-amd64 sbom-arm64)
if [ -f "$assets/build-inputs.json" ]; then inventories+=(source); fi
for inventory in "${inventories[@]}"; do
  for format in spdx cdx; do
    file="$inventory.$format.json"
    "$tools/sbomqs" score "$assets/$file" --json |
      jq -er --arg file "$file" '.files | select(length == 1) | .[0] |
        select(.num_components > 0 and (.sbom_quality_score | type == "number")) |
        "- `\($file)` scored \(.sbom_quality_score * 100 | round / 100)/10 (\(.num_components) components)"' \
        >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
  done
done
failed=0
for arch in amd64 arm64; do
  "$tools/trivy" sbom --scanners vuln --severity HIGH,CRITICAL --exit-code 1 \
    "$assets/sbom-$arch.spdx.json" || failed=1
done
exit "$failed"
