#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
"$repo_root/hack/lab/bootstrap.sh"
helm=${HELM:-$repo_root/bin/helm}
# renovate: datasource=helm depName=cert-manager registryUrl=https://charts.jetstack.io
CERT_MANAGER_CHART_VERSION=v1.21.3
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-controller
CERT_MANAGER_CONTROLLER_IMAGE=quay.io/jetstack/cert-manager-controller:v1.21.3@sha256:9f4f96a33c7774cef24466fcd85031997531a03a8d117f151126baa8d1290dcc
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-webhook
CERT_MANAGER_WEBHOOK_IMAGE=quay.io/jetstack/cert-manager-webhook:v1.21.3@sha256:055ac8e9de6a0ba6763794838fe38944acc650f68ebe1b01dd8be079e580f458
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-cainjector
CERT_MANAGER_CAINJECTOR_IMAGE=quay.io/jetstack/cert-manager-cainjector:v1.21.3@sha256:083d0e906f8eb44e255fe4ff817ae54e49f9ed82e22f1011bb4e9e4f4b8a641f
# renovate: datasource=docker depName=quay.io/jetstack/cert-manager-startupapicheck
CERT_MANAGER_STARTUPAPICHECK_IMAGE=quay.io/jetstack/cert-manager-startupapicheck:v1.21.3@sha256:1c519d4afca1413d1e4ccd78bdc756184418ab55a34569a3b3de39d32f9974e1
for image in "$CERT_MANAGER_CONTROLLER_IMAGE" "$CERT_MANAGER_WEBHOOK_IMAGE" "$CERT_MANAGER_CAINJECTOR_IMAGE" \
  "$CERT_MANAGER_STARTUPAPICHECK_IMAGE"; do
  if [[ "$image" != *":${CERT_MANAGER_CHART_VERSION}@"* ]]; then
    echo "cert-manager chart and image versions must match" >&2
    exit 1
  fi
done
"$helm" upgrade --install cert-manager cert-manager --repo https://charts.jetstack.io \
  --version "$CERT_MANAGER_CHART_VERSION" --namespace cert-manager --create-namespace --kube-context "$LAB_CONTEXT" \
  --set crds.enabled=true --set image.digest="${CERT_MANAGER_CONTROLLER_IMAGE##*@}" \
  --set webhook.image.digest="${CERT_MANAGER_WEBHOOK_IMAGE##*@}" \
  --set cainjector.image.digest="${CERT_MANAGER_CAINJECTOR_IMAGE##*@}" \
  --set startupapicheck.image.digest="${CERT_MANAGER_STARTUPAPICHECK_IMAGE##*@}" --wait --timeout 5m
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
