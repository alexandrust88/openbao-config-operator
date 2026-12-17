#!/usr/bin/env bash
set -euo pipefail

controller=${1:-}
case "$controller" in
  kyverno | sigstore) ;;
  *) echo "usage: $0 kyverno|sigstore [tag]" >&2; exit 2 ;;
esac
inventory=inventory/releases.json
repo=$(jq -er .repository "$inventory")
image=ghcr.io/$repo
tag=${2:-}
mkdir -p .tmp
work=$(mktemp -d "$PWD/.tmp/admission.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

if [[ ${GITHUB_EVENT_NAME:-} == pull_request ]]; then
  tag=$(jq -er .fixture "$inventory")
  hack/release/check-version.sh "$tag"
  digest=$(jq -er '.releases[.fixture].imageDigest' "$inventory")
  [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
  release="$image@$digest"
else
  if [[ ${GITHUB_EVENT_NAME:-} == workflow_run ]]; then
    : "${tag:?missing release tag}" "${EXPECTED_SHA:?missing release commit}"
  fi
  if [[ -z $tag ]]; then
    tag=$(gh release view --repo "$repo" --json tagName --jq .tagName)
  fi
  hack/release/check-version.sh "$tag"
  if [[ -n ${EXPECTED_SHA:-} ]]; then
    commit=$(gh api "repos/$repo/commits/$tag" --jq .sha)
    [[ $commit == "$EXPECTED_SHA" ]] || { echo "unexpected release commit" >&2; exit 1; }
  fi
  immutable=$(gh api "repos/$repo/releases/tags/$tag" --jq .immutable)
  [[ $immutable == true ]] || { echo "release is mutable" >&2; exit 1; }
  gh release download "$tag" --repo "$repo" --pattern install.yaml --dir "$work"
  gh release verify-asset "$tag" "$work/install.yaml" --repo "$repo"
  unset GH_TOKEN
  make yq
  release=$(bin/yq -N 'select(.kind == "Deployment") | .spec.template.spec.containers[] | select(.name == "manager") | .image' "$work/install.yaml")
  digest=${release#"$image"@}
  [[ $digest =~ ^sha256:[a-f0-9]{64}$ && $release == "$image@$digest" ]] || {
    echo "expected exactly one digest-pinned manager image in $tag" >&2
    exit 1
  }
fi
policy="$work/policy.yaml"
sed "s|@refs/tags/v[0-9][0-9.]*$|@refs/tags/$tag|" "config/admission/$controller.yaml" > "$policy"
grep -qF "subject: https://github.com/$repo/.github/workflows/release.yml@refs/tags/$tag" "$policy"
echo "Checking $tag ($release)"
other=ghcr.io/sigstore/policy-controller/policy-controller@sha256:0492bb264fb1d9bdc8e3f343ef542cc85b7dd7c7fd8d9524b453c2bd31a1d128
make kind helm
cluster=obco-$controller-$(tr '[:upper:]' '[:lower:]' <<<"${work##*.}")
export KUBECONFIG="$work/kubeconfig"
trap 'bin/kind delete cluster --name "$cluster"; rm -rf -- "$work"' EXIT
make setup-test-e2e KIND_CLUSTER="$cluster"
test "$(kubectl config current-context)" = "kind-$cluster"
kubectl create namespace obco-system

fetch() {
  curl -fsSL --retry 3 "$1" -o "$work/$2"
  (cd "$work" && echo "$3  $2" | shasum -a 256 -c -)
}

if [[ $controller == kyverno ]]; then
  fetch https://github.com/kyverno/kyverno/releases/download/v1.20.0/install.yaml kyverno.yaml \
    a93cbe980ce77142f6a5b2c0fdee72a2aaa7b1d0434116d2adbed1909dc9483e
  sed -e 's|/kyvernopre:v1.20.0"|/kyvernopre@sha256:339067e083430e0c97007541bef9cfdbac89bee13f7228772c77ae8aead14b8b"|' \
    -e 's|/kyverno:v1.20.0"|/kyverno@sha256:9de49c5416ea536f00a205527197ac048abdf32c5a75d633cd9afff8928f359d"|' \
    -e 's|/reports-controller:v1.20.0"|/reports-controller@sha256:f54e3cc106fadb1a615d0ec11c42f741f51d3580a5f70dfbe7bd7ec58864ef03"|' \
    -e 's|/cleanup-controller:v1.20.0"|/cleanup-controller@sha256:0f9ce0c203561c52499e871a987ff987371f57385fcafe7af1a01dfd6db1feee"|' \
    -e 's|/background-controller:v1.20.0"|/background-controller@sha256:c72df38320a48fc9de10f9d23d087a117853bb08207b7f60f6d1e8457fb3ddb7"|' \
    "$work/kyverno.yaml" | kubectl apply --server-side -f - >/dev/null
  kubectl rollout status -n kyverno deployment/kyverno-admission-controller --timeout=240s
  unmatched='require a single digest-pinned operator container'
  sbom='missing signed release SBOM'
  provenance='missing signed release provenance'
  identity='missing release signature'
else
  fetch https://github.com/sigstore/helm-charts/releases/download/policy-controller-0.10.8/policy-controller-0.10.8.tgz controller.tgz \
    71ecc9f1168dd7ad04b2f7456c2d492b5ca3e09a31883bb71f6369213ceeb814
  bin/helm install policy-controller "$work/controller.tgz" --namespace cosign-system --create-namespace \
    --set-string "webhook.image.version=${other##*@}" --set-string webhook.configData.no-match-policy=deny \
    --set cosign.webhookTimeoutSeconds.mutating=30,cosign.webhookTimeoutSeconds.validating=30 \
    --no-hooks --wait --timeout 4m
  kubectl label namespace obco-system policy.sigstore.dev/include=true
  unmatched='no matching policies'
  sbom='no matching attestations with type https://example.invalid/missing-sbom'
  provenance='no matching attestations with type https://example.invalid/missing-provenance'
  identity='no matching attestations|attestation keyless validation failed'
fi

# Webhook registration and policy changes propagate asynchronously.
check_admission() {
  local ref=$1 expected=$2 result deadline=$((SECONDS + 120))
  while (( SECONDS < deadline )); do
    if result=$(kubectl -n obco-system run manager --image="$ref" --restart=Never --dry-run=server -o json 2>&1); then
      if [[ $expected == allow ]] && jq -e --arg ref "$ref" '
        .kind == "Pod" and .metadata.namespace == "obco-system" and
        (.spec.containers | length == 1 and .[0].image == $ref)' <<<"$result" >/dev/null; then
        echo "allowed $ref"
        return
      fi
      result="unexpected admission or mutated image"
    elif [[ $expected != allow && $result == *"denied the request"* && $result =~ $expected &&
            ! $result =~ timeout|timed.out|connection.refused|Too.Many.Requests|rate.limit|context.deadline ]]; then
      echo "denied $ref ($expected)"
      return
    fi
    sleep 3
  done
  echo "expected $expected for $ref, received $result" >&2
  exit 1
}

# A completed rollout can precede API server connectivity to the policy webhook.
install_policy() {
  local result deadline=$((SECONDS + 120)) webhook_suffix=.clusterimagepolicy.sigstore.dev
  if [[ $controller == kyverno ]]; then webhook_suffix=-policy.kyverno.svc; fi
  until result=$(kubectl apply --request-timeout=30s -f "$policy" 2>&1); do
    echo "$result" >&2
    if [[ $result != *'failed calling webhook "'*"$webhook_suffix\""* ||
          ! $result =~ connection.refused|no.endpoints.available|context.deadline.exceeded|i/o.timeout ]] ||
        (( SECONDS >= deadline )); then
      return 1
    fi
    sleep 3
  done
  echo "$result"
}

install_policy
check_admission "$other" "$unmatched"
if [[ $controller == kyverno ]]; then
  check_admission "$image:$tag" "$unmatched"
fi
check_admission "$release" allow
sed 's|https://spdx.dev/Document|https://example.invalid/missing-sbom|' "$policy" | kubectl apply -f -
check_admission "$release" "$sbom"
sed 's|https://slsa.dev/provenance/v1|https://example.invalid/missing-provenance|' "$policy" | kubectl apply -f -
check_admission "$release" "$provenance"
kubectl apply -f "$policy"
check_admission "$release" allow
sed 's|/release.yml@|/other.yml@|' "$policy" | kubectl apply -f -
check_admission "$release" "$identity"
kubectl apply -f "$policy"
check_admission "$release" allow
