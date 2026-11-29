#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
"$repo_root/hack/lab/bootstrap.sh"
helm=${HELM:-$repo_root/bin/helm}
# renovate: datasource=helm depName=cert-manager registryUrl=https://charts.jetstack.io
CERT_MANAGER_CHART_VERSION=v1.21.3
"$helm" upgrade --install cert-manager cert-manager --repo https://charts.jetstack.io \
  --version "$CERT_MANAGER_CHART_VERSION" --namespace cert-manager --create-namespace --kube-context "$LAB_CONTEXT" \
  --set crds.enabled=true --wait --timeout 5m
python3 "$repo_root/hack/lab/pki.py" up
# renovate: datasource=helm depName=trust-manager registryUrl=https://charts.jetstack.io
TRUST_MANAGER_CHART_VERSION=v0.20.2
# renovate: datasource=docker depName=quay.io/jetstack/trust-manager
TRUST_MANAGER_IMAGE=quay.io/jetstack/trust-manager:v0.20.2@sha256:c446258c1ac5bcd0558802dd8db2ef490d6ecdaff4b9c9aa7e45ac73f35b20e5
if [[ "$TRUST_MANAGER_IMAGE" != "quay.io/jetstack/trust-manager:${TRUST_MANAGER_CHART_VERSION}@"* ]]; then
  echo "trust-manager chart and image versions must match" >&2
  exit 1
fi
"$helm" upgrade --install trust-manager trust-manager --repo https://charts.jetstack.io \
  --version "$TRUST_MANAGER_CHART_VERSION" --namespace cert-manager --kube-context "$LAB_CONTEXT" \
  --set app.trust.namespace=cert-manager --set defaultPackage.enabled=false \
  --set image.digest="${TRUST_MANAGER_IMAGE##*@}" --wait --timeout 5m
