#!/usr/bin/env bash
# Release vulnerability gate: fails on any high or critical finding in the given SBOMs that hack/release/grype.yaml does
# not ignore. Every ignore entry needs a reason of the form "until YYYY-MM-DD: <justification>"; an expired entry fails.
# Writes the vulnerability database status next to the first SBOM (grype-db-status.json) and, in GitHub Actions, to the
# step summary.
# Usage: hack/release/scan.sh <sbom.spdx.json>...
set -euo pipefail

[ $# -ge 1 ] || { echo "usage: $0 <sbom>..." >&2; exit 2; }
repo_root=$(cd "$(dirname "$0")/../.." && pwd)
config=$repo_root/hack/release/grype.yaml
grype=${GRYPE:-grype}
yq=${YQ:-yq}

today=$(date -u +%F)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
"$yq" -r '.ignore // [] | .[] | [.vulnerability // "", .reason // ""] | @tsv' "$config" > "$work/ignore"
bad=0
while IFS=$'\t' read -r vuln reason; do
  [ -n "$vuln" ] || continue
  if ! [[ $reason =~ ^until\ ([0-9]{4}-[0-9]{2}-[0-9]{2}):\ .+ ]]; then
    echo "scan: ignore for $vuln needs reason \"until YYYY-MM-DD: <justification>\"" >&2
    bad=1
  elif [[ ${BASH_REMATCH[1]} < $today ]]; then
    echo "scan: ignore for $vuln expired on ${BASH_REMATCH[1]}" >&2
    bad=1
  fi
done < "$work/ignore"
[ "$bad" -eq 0 ] || exit 1

for sbom in "$@"; do
  echo "scan: $sbom"
  rc=0
  "$grype" "sbom:$sbom" --config "$config" --fail-on high --output json > "$work/result" || rc=$?
  jq -r '.matches[] | select(.vulnerability.severity == "Critical" or .vulnerability.severity == "High")
    | [.vulnerability.id, .vulnerability.severity, .artifact.name, .artifact.version] | @tsv' "$work/result"
  if [ "$rc" -ne 0 ]; then exit "$rc"; fi
  if [ -n "${PLATFORM_DIGESTS:-}" ]; then
    arch=$(basename "$sbom" .spdx.json)
    arch=${arch#sbom-}
    digest=$(awk -v platform="linux/$arch" '$1 == platform {print $2}' <<<"$PLATFORM_DIGESTS")
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
    jq -e --arg digest "$digest" --arg sbom "$(shasum -a 256 "$sbom" | awk '{print $1}')" \
      --arg policy "$(shasum -a 256 "$config" | awk '{print $1}')" '
      select(.descriptor.version and .descriptor.db.status.built and (.matches | type == "array")) |
      {imageDigest:$digest, sbomSHA256:$sbom, policySHA256:$policy, threshold:"high", result:"pass",
       scanner:.descriptor.version, databaseBuilt:.descriptor.db.status.built,
       counts:(.matches | group_by(.vulnerability.severity) | map({key:.[0].vulnerability.severity,value:length}) | from_entries),
       ignored:[.ignoredMatches[]? | .vulnerability.id] | unique}
      | select((.counts.High // 0) + (.counts.Critical // 0) == 0)' "$work/result" > "$(dirname "$sbom")/vulnerability-$arch.json"
  fi
done

status=$(dirname "$1")/grype-db-status.json
"$grype" db status -o json >"$status"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  jq -r '"Vulnerability database: built \(.built), schema \(.schemaVersion), checksum \(.checksum
    // ((.from // "" | capture("checksum=(?<c>[^&]+)") | .c | sub("%3A"; ":"))? ) // "unknown")"' "$status" >>"$GITHUB_STEP_SUMMARY"
fi
