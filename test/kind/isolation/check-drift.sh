#!/usr/bin/env bash
set -euo pipefail

denied=(
  aclpolicies.sys.obco.dev/{escalate,cross-namespace,foreign-connection,via-borrowed-sa,via-into-tenant-a,via-platform,via-a-only}
  kvsecrets.secrets.obco.dev/foreign-secret
  baoconnections.core.obco.dev/{borrowed-sa,into-tenant-a,a-only}
)
policies='["escalate-b","app-b-cross","app-b-dotdot","app-b-foreign","app-b-borrowed","app-b-login","app-b-platform","app-b-server"]'

# Cover two drift intervals even with +20% jitter.
until_time=$((SECONDS + E2E_DRIFT_SECONDS * 5 / 2))
while true; do
  kubectl -n e2e-tenant-b get "${denied[@]}" -o json |
    jq -e --argjson count "${#denied[@]}" '
      (.items | length) == $count and
      all(.items[]; [.status.conditions[] | select(.type == "Ready").status] == ["False"])' >/dev/null
  for ns in - tenant-a tenant-b; do
    e2e-bao "$ns" list -format=json sys/policies/acl |
      jq -e --argjson denied "$policies" 'type == "array" and all(.[]; . as $name | $denied | index($name) == null)' >/dev/null
    e2e-bao-absent "$ns" secret/data/b-from-a
  done
  if ((SECONDS >= until_time)); then break; fi
  sleep 5
done
