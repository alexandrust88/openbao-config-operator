#!/usr/bin/env bash
set -euo pipefail

cd "${OBCO_ROOT:?}"
export KUBECONFIG="${OBCO_KUBECONFIG:?}" KIND_CLUSTER="${QUICKSTART_CLUSTER:?}"
[[ $(kubectl config current-context) == "kind-$KIND_CLUSTER" ]] || exit 1
export SKIP_KIND_CREATE=1 CLEANUP=0
case ${1:?expected a documentation scenario} in
  quickstart)
    export IMAGE="${E2E_IMG:?}" CHART_REF=charts/openbao-config-operator
    VERSION=$(yq -er '.version' "$CHART_REF/Chart.yaml")
    export VERSION ;;
  tutorial-platform-owner|tutorial-multiple-instances|tutorial-tenant-onboarding|tutorial-team-onboarding|uninstall) ;;
  *) exit 2 ;;
esac
# Keep raw command output out of CI reports.
if ! "hack/docs/$1.sh" 2>&1 | awk '/^[a-z-]+: failed at line [0-9]+$/ { print }'; then
  echo "Documentation scenario failed: $1" >&2
  exit 1
fi
