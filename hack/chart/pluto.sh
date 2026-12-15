#!/usr/bin/env bash
set -euo pipefail

directory=${1:?expected a directory of rendered YAML manifests}
pluto=${PLUTO:-pluto}
target=v1.37.0

# The same API was deprecated in 1.21 and removed in 1.25. A scanner error must fail both probes.
probe() {
  local version=$1 expected=$2 result status=0
  result=$("$pluto" detect --target-versions "k8s=$version" -o json - <<'YAML'
apiVersion: policy/v1beta1
kind: PodDisruptionBudget
metadata:
  name: pluto-probe
YAML
  ) || status=$?
  if [[ $status != "$expected" ]] || ! jq -se --arg version "$version" '
    length == 1 and (.[0] | .["target-versions"].k8s == $version and .items[0].name == "pluto-probe" and
    .items[0].api["replacement-api"] == "policy/v1")' <<<"$result" >/dev/null; then
    echo "Pluto probe for $version expected exit $expected, got $status: $result" >&2
    exit 1
  fi
}
probe v1.24.0 2
probe "$target" 3

for manifest in "$directory"/*.yaml; do
  [[ -f $manifest && -s $manifest ]] || { echo "missing or empty manifest: $manifest" >&2; exit 1; }
  echo "Checking $manifest against Kubernetes $target"
  "$pluto" detect --target-versions "k8s=$target" -o wide "$manifest"
done
