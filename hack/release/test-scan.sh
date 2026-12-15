#!/usr/bin/env bash
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cat > "$tmp/grype" <<'STUB'
#!/usr/bin/env bash
if [ "$1" = db ]; then echo '{"valid":true}'; exit 0; fi
printf '{"descriptor":{"version":"test","db":{"status":{"built":"2026-01-01"}}},"matches":[{"vulnerability":{"severity":"%s"}}]}' "$SEVERITY"
exit "$RESULT"
STUB
chmod +x "$tmp/grype"
export GRYPE="$tmp/grype" SEVERITY=Medium RESULT=0
export GITHUB_STEP_SUMMARY="$tmp/summary"
digest="sha256:$(printf '%064d' 1)"
export PLATFORM_DIGESTS="linux/amd64 $digest"
sbom="$tmp/sbom-amd64.spdx.json"
echo '{}' > "$sbom"
scan="$(dirname "$0")/scan.sh"
"$scan" "$sbom"
jq -e --arg digest "$digest" '.imageDigest == $digest and .counts.Medium == 1 and
  .databaseBuilt == "2026-01-01" and .result == "pass"' "$tmp/vulnerability-amd64.json" >/dev/null
reject() {
  if "$@" >/dev/null 2>&1; then echo "expected scan rejection" >&2; exit 1; fi
}
SEVERITY=Critical reject "$scan" "$sbom"
RESULT=2 reject "$scan" "$sbom"
PLATFORM_DIGESTS="linux/arm64 $digest" reject "$scan" "$sbom"
YQ=false reject "$scan" "$sbom"
