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
trap 'rm -rf -- "$work"' EXIT
cluster=obco-release-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}
export KUBECONFIG="$work/kubeconfig"
make create-test-e2e KIND_CLUSTER="$cluster"
trap 'bin/kind delete cluster --name "$cluster"; rm -rf -- "$work"' EXIT
hack/ci/kind-mirror.sh "$cluster"
test "$(kubectl config current-context)" = "kind-$cluster"
bin/helm install "$name" "$chart" --verify --keyring .github/pgp-public-key.asc \
  --namespace "$name" --create-namespace --wait --timeout 5m
export RELEASE_IMAGE="$expected"
hack/e2e/check-kind.sh test/helm-kind/smoke "${ARTIFACTS_DIR:-.tmp/release-smoke}" "kind-$cluster"
echo "Verified $tag on kind with $expected"
