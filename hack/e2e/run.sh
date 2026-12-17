#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$PWD/hack/e2e/bin:$PWD/bin:$PATH"
cluster=${KIND_CLUSTER:?}
context=kind-$cluster
image=${E2E_IMG:-example.com/openbao-config-operator:local}
out=${E2E_OUT:-$PWD/.tmp/e2e}
operator=openbao-config-operator
export E2E_BAO_NAMESPACE=openbao
export E2E_BAO_ADDR=https://openbao-active.openbao.svc:8200
export E2E_OPERATOR_NAMESPACE=$operator
E2E_DRIFT_SECONDS=$(yq -er '.extraArgs[0] | capture("^--drift-interval-critical=(?P<seconds>[0-9]+)s$").seconds' test/kind/operator-values.yaml)
export E2E_DRIFT_SECONDS

mkdir -p "$out"
command -v chainsaw >/dev/null || { echo 'install Chainsaw before running kind tests' >&2; exit 1; }

umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export KUBECONFIG="$work/config"
"${KIND:-kind}" get kubeconfig --name "$cluster" >"$KUBECONFIG"
[[ $(kubectl config current-context) == "$context" ]] || exit 1

namespaces=$(kubectl get namespaces -o name)
while IFS= read -r resource; do
  case "$resource" in
    namespace/"$operator"|namespace/"$E2E_BAO_NAMESPACE"|namespace/e2e-*)
      echo "refusing to reuse $resource on $context" >&2
      exit 1 ;;
  esac
done <<< "$namespaces"
binding=hack/e2e/openbao-auth.yaml
existing=$(kubectl get -f "$binding" --ignore-not-found -o name)
[[ -z $existing ]] || { echo "refusing to reuse $existing on $context" >&2; exit 1; }

if [[ ${E2E_SKIP_IMAGE_BUILD:-false} != true ]]; then
  docker build -t "$image" .
  image=$(hack/ci/local-image.sh "$image")
  "${KIND:-kind}" load docker-image "$image" --name "$cluster"
fi
[[ ${image##*/} == *:* && $image != *@* ]] || { echo 'expected repository:tag' >&2; exit 1; }

export E2E_IMG="$image"

export E2E_RUN_ID=${work##*/}
created_operator=false
created_bao=false
created_binding=false

cleanup() {
  local status=$?
  if [[ ${E2E_KEEP:-false} != true ]]; then
    if "$created_operator"; then
      "${HELM:-helm}" uninstall "$operator" -n "$operator" --ignore-not-found --wait || status=1
      kubectl delete namespace "$operator" --ignore-not-found --timeout=2m || status=1
    fi
    if "$created_binding"; then
      kubectl delete -f "$binding" --ignore-not-found --timeout=2m || status=1
    fi
    if "$created_bao"; then
      kubectl delete namespace "$E2E_BAO_NAMESPACE" --ignore-not-found --timeout=2m || status=1
    fi
  fi
  rm -rf -- "$work"
  exit "$status"
}
trap cleanup EXIT
# A concurrent run can claim a name between the preflight and creation.
kubectl create namespace "$E2E_BAO_NAMESPACE"
created_bao=true
kubectl create -f "$binding"
created_binding=true
hack/e2e/tls.sh
kubectl apply -f hack/e2e/openbao.yaml
kubectl -n "$E2E_BAO_NAMESPACE" rollout status statefulset/openbao --timeout=300s
python3 test/kind/core/ha.py topology
export E2E_TOKEN_FILE="$work/token"
# shellcheck disable=SC2016 # AppRole inputs are expanded inside the pod.
kubectl -n "$E2E_BAO_NAMESPACE" exec statefulset/openbao -- sh -ec \
  'bao write -field=token auth/approle/login role_id="$E2E_ROLE_ID" secret_id="$E2E_SECRET_ID"' >"$E2E_TOKEN_FILE"
test -s "$E2E_TOKEN_FILE"
e2e-bao - token lookup -field=ttl >/dev/null
kubectl create namespace "$operator"
created_operator=true
"${HELM:-helm}" install "$operator" charts/openbao-config-operator \
  --namespace "$operator" -f test/kind/operator-values.yaml \
  --set-string "image.repository=${image%:*}" --set-string "image.tag=${image##*:}" --wait --timeout 5m

hack/e2e/check-kind.sh test/kind "$out" "$context"
