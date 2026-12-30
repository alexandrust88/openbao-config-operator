#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
"$repo_root/hack/lab/bootstrap.sh"
helm=${HELM:-$repo_root/bin/helm}
# renovate: datasource=helm depName=cert-manager registryUrl=https://charts.jetstack.io
CERT_MANAGER_CHART_VERSION=v1.22.0
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-controller
CERT_MANAGER_CONTROLLER_IMAGE=quay.io/jetstack/cert-manager-controller:v1.22.0@sha256:cf1702d844d598bb53e8a4dd4effe4f841b3794859283f82fb8f450dd0e46802
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-webhook
CERT_MANAGER_WEBHOOK_IMAGE=quay.io/jetstack/cert-manager-webhook:v1.22.0@sha256:22153db422d5069ee492b77d62891e4b8b9ab9dd11f18eaee0ff24d4af89ee5b
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-cainjector
CERT_MANAGER_CAINJECTOR_IMAGE=quay.io/jetstack/cert-manager-cainjector:v1.22.0@sha256:bdadc8b553f396f148ad62586b573f8faf47a1e4fc4891114374e1ac387aa7ca
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-startupapicheck
CERT_MANAGER_STARTUPAPICHECK_IMAGE=quay.io/jetstack/cert-manager-startupapicheck:v1.22.0@sha256:311055fc234654f6a1fa2d2ab3056e4e50c78bd5bad8874122da53ff19cb151b
for image in "$CERT_MANAGER_CONTROLLER_IMAGE" "$CERT_MANAGER_WEBHOOK_IMAGE" "$CERT_MANAGER_CAINJECTOR_IMAGE" \
  "$CERT_MANAGER_STARTUPAPICHECK_IMAGE"; do
  if [[ "$image" != *":${CERT_MANAGER_CHART_VERSION}@"* ]]; then
    echo "cert-manager chart and image versions must match" >&2
    exit 1
  fi
done
"$repo_root/hack/lab/install-chart.sh" "$helm" https://charts.jetstack.io cert-manager "$CERT_MANAGER_CHART_VERSION" cert-manager --namespace cert-manager --create-namespace --kube-context "$LAB_CONTEXT" \
  --set crds.enabled=true --set image.digest="${CERT_MANAGER_CONTROLLER_IMAGE##*@}" \
  --set webhook.image.digest="${CERT_MANAGER_WEBHOOK_IMAGE##*@}" \
  --set cainjector.image.digest="${CERT_MANAGER_CAINJECTOR_IMAGE##*@}" \
  --set startupapicheck.image.digest="${CERT_MANAGER_STARTUPAPICHECK_IMAGE##*@}" --wait --timeout 5m
python3 "$repo_root/hack/lab/pki.py" up
# renovate: datasource=helm depName=trust-manager registryUrl=https://charts.jetstack.io
TRUST_MANAGER_CHART_VERSION=v0.26.0
# renovate: datasource=docker depName=quay.io/jetstack/trust-manager
TRUST_MANAGER_IMAGE=quay.io/jetstack/trust-manager:v0.26.0@sha256:783afe31d39f122a811b96ac3aedab9f358488088df21622ae5b057b4a38b5c2
if [[ "$TRUST_MANAGER_IMAGE" != "quay.io/jetstack/trust-manager:${TRUST_MANAGER_CHART_VERSION}@"* ]]; then
  echo "trust-manager chart and image versions must match" >&2
  exit 1
fi
"$repo_root/hack/lab/install-chart.sh" "$helm" https://charts.jetstack.io trust-manager "$TRUST_MANAGER_CHART_VERSION" trust-manager --namespace cert-manager --kube-context "$LAB_CONTEXT" \
  --set app.trust.namespace=cert-manager --set defaultPackage.enabled=false \
  --set image.digest="${TRUST_MANAGER_IMAGE##*@}" --wait --timeout 5m
