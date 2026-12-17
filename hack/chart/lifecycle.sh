#!/usr/bin/env bash
# Chart lifecycle checks against a throwaway kind cluster: release packaging, fresh install, upgrade from the pinned
# released chart, rollback, uninstall with and without crds.keep, reinstall with crds.install=false and the
# crds.install/crds.keep guard. Every step asserts cluster or release state, not only exit codes. The last step deletes
# the operator's CRDs, so the script only runs against a kind-* context.
#
# Environment:
#   IMAGE             manager image already loaded into the kind cluster, as repository:tag (required)
#   KIND_CLUSTER      kind cluster name (default obco-helm); the script uses the context kind-$KIND_CLUSTER
#   CHART_DIR         chart under test (default charts/openbao-config-operator)
#   NAMESPACE         release namespace (default openbao-config-operator)
#   ARTIFACTS_DIR     where diagnostics are written on failure (default .tmp/helm-lifecycle)
#   HELM, KUBECTL, YQ tool overrides (default helm, kubectl, yq from PATH); jq and git come from PATH
set -Eeuo pipefail

cd "$(dirname "$0")/../.."

IMAGE=${IMAGE:-}
KIND_CLUSTER=${KIND_CLUSTER:-obco-helm}
CHART_DIR=${CHART_DIR:-charts/openbao-config-operator}
NAMESPACE=${NAMESPACE:-openbao-config-operator}
ARTIFACTS_DIR=${ARTIFACTS_DIR:-.tmp/helm-lifecycle}
helm_bin=${HELM:-helm}
kubectl_bin=${KUBECTL:-kubectl}

release=openbao-config-operator
nokeep_release=obco-nokeep
nokeep_namespace=$NAMESPACE-nokeep
cr_namespace=obco-lifecycle
context=kind-$KIND_CLUSTER
ctx_args=(--context "$context")
helm_ctx_args=(--kube-context "$context")

fail() {
  echo "lifecycle: FAIL: $*" >&2
  exit 1
}

step() {
  printf '\n==== [%3ss] %s ====\n' "$SECONDS" "$*"
}

k() { "$kubectl_bin" "${ctx_args[@]}" "$@"; }
h() { "$helm_bin" "${helm_ctx_args[@]}" "$@"; }

umask 077
work=$(mktemp -d)

diagnostics() {
  local ns
  h list -A || true
  for ns in "$NAMESPACE" "$nokeep_namespace"; do
    echo "--- namespace $ns"
    h -n "$ns" history "$release" || true
    h -n "$ns" history "$nokeep_release" || true
    k -n "$ns" get deploy,rs,pods,lease -o wide || true
  done
  k get pods -A -o wide || true
  k get events -A --sort-by=.lastTimestamp \
    -o custom-columns=NS:.metadata.namespace,OBJECT:.involvedObject.name,TYPE:.type,REASON:.reason |
    tail -n 150 || true
  k get crd -o custom-columns='NAME:.metadata.name,RELEASE:.metadata.annotations.meta\.helm\.sh/release-name,POLICY:.metadata.annotations.helm\.sh/resource-policy,CHART:.metadata.labels.helm\.sh/chart' |
    grep -E 'NAME|obco\.dev' || true
  k -n "$cr_namespace" get aclpolicies.sys.obco.dev -o name || true
}

on_exit() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    step "failed (exit $status): diagnostics in $ARTIFACTS_DIR/diagnostics.log"
    mkdir -p "$ARTIFACTS_DIR"
    diagnostics >"$ARTIFACTS_DIR/diagnostics.log" 2>&1 || true
    cat "$ARTIFACTS_DIR/diagnostics.log"
  fi
  rm -rf -- "$work"
  exit "$status"
}
trap 'rm -rf -- "$work"' EXIT

[ -n "$IMAGE" ] || fail "IMAGE is required: the operator image loaded into kind cluster $KIND_CLUSTER (repository:tag)"
case ${IMAGE##*/} in
  *:*) ;;
  *) fail "IMAGE must be repository:tag, got $IMAGE" ;;
esac
export IMAGE CHART_DIR KIND_CLUSTER
export LIFECYCLE_NAMESPACE=$NAMESPACE LIFECYCLE_WORK=$work KUBECONFIG="$work/kubeconfig"
"${KIND:-bin/kind}" get kubeconfig --name "$KIND_CLUSTER" >"$KUBECONFIG"
[[ $("$kubectl_bin" config current-context) == "$context" ]] || fail "unexpected kind context"
existing=$(k get crd -o json | jq -r '.items[].spec.group | select(endswith(".obco.dev"))')
[[ -z $existing ]] || fail "refusing to take ownership of existing operator CRDs"
existing=$(k get namespace "$NAMESPACE" "$nokeep_namespace" "$cr_namespace" --ignore-not-found -o name)
[[ -z $existing ]] || fail "lifecycle namespaces already exist"
trap on_exit EXIT
hack/e2e/check-kind.sh test/helm-kind/lifecycle "$ARTIFACTS_DIR" "$context"
