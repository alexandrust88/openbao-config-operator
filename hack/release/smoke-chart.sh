#!/usr/bin/env bash
# Run only after verify-release.sh has authenticated the downloaded chart and installer.
set -euo pipefail

tag=${1:?release tag required}
assets=${2:?verified release directory required}
hack/release/check-version.sh "$tag"
name=openbao-config-operator
chart="$assets/$name-${tag#v}.tgz"
expected=$(bin/yq -N 'select(.kind == "Deployment") | .spec.template.spec.containers[] | select(.name == "manager") | .image' "$assets/install.yaml")
repo="ghcr.io/${GITHUB_REPOSITORY,,}"
digest=${expected#"$repo"@}
[[ $digest =~ ^sha256:[a-f0-9]{64}$ && $expected == "$repo@$digest" ]] || {
  echo "Expected exactly one digest-pinned manager image in $tag" >&2
  exit 1
}

work=$(mktemp -d)
cluster=obco-release-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}
export KUBECONFIG="$work/kubeconfig"
trap 'bin/kind delete cluster --name "$cluster"; rm -rf -- "$work"' EXIT
make setup-test-e2e KIND_CLUSTER="$cluster"
test "$(kubectl config current-context)" = "kind-$cluster"
bin/helm install "$name" "$chart" --verify --keyring .github/pgp-public-key.asc \
  --namespace "$name" --create-namespace --wait --timeout 5m
kubectl -n "$name" rollout status "deployment/$name" --timeout=90s
kubectl -n "$name" get pods -l "app.kubernetes.io/instance=$name" -o json |
  jq -e --arg image "$expected" '
    (.items | length > 0) and all(.items[];
      [.spec.containers[] | select(.name == "manager") | .image] == [$image] and
      [.status.containerStatuses[] | select(.name == "manager") | .ready] == [true])' >/dev/null || {
    echo "Expected all manager pods to be Ready with $expected" >&2
    exit 1
  }
echo "Verified $tag on kind with $expected"
