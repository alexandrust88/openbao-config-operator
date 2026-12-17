#!/usr/bin/env bash
# Run only against the caller's kind context, never the default kubeconfig context.
set -euo pipefail
export OBCO_ROOT="$PWD" OBCO_KUBECONFIG="${KUBECONFIG:-}" PATH="$PWD/bin:$PATH"
suite=${1:?expected a suite directory}
out=${2:?expected a report directory}
context=${3:?expected a kind context}
name=${4:-junit}
[[ $context =~ ^kind-[a-z0-9][a-z0-9-]*$ && $name =~ ^[a-z0-9][a-z0-9-]*$ ]] || exit 2
[[ $(kubectl config get-contexts "$context" -o name) == "$context" ]] || exit 1
umask 077
mkdir -p "$out"
raw=$(mktemp -d)
trap 'rm -rf -- "$raw"' EXIT
status=0
rm -f -- "$out/$name.xml"
chainsaw test --config test/kind/.chainsaw.yaml --kube-context "$context" \
  --report-path "$raw" --report-name "$name" "$suite" || status=$?
if [[ ! -s "$raw/$name.xml" ]]; then
  echo "Chainsaw produced no JUnit report for $suite (exit $status)" >&2
  exit 1
fi
python3 hack/e2e/check-report.py "$raw/$name.xml" "$suite" "$out/$name.xml"
exit "$status"
