#!/usr/bin/env bash
set -euo pipefail

ns=${1:?}
config=sys/external-keys/configs/e2e-transit
e2e-bao "$ns" secrets enable -path=e2e-external-transit transit
e2e-bao "$ns" secrets enable -path=e2e-external-pki pki

# The provider credential stays in the pipe, never in the manifests, command line or report.
kubectl -n "$E2E_BAO_NAMESPACE" get configmap openbao-ca -o json |
  jq -e --rawfile credential "$E2E_TOKEN_FILE" --arg address "$E2E_BAO_ADDR" '
    {plugin: "transit", address: $address, mount_path: "e2e-external-backend",
     token: ($credential | rtrimstr("\n")), namespace: "", tls_ca_cert_bytes: .data["ca.crt"]}' |
  e2e-bao "$ns" write "$config" - >/dev/null 2>&1 || { echo "provider setup failed" >&2; exit 1; }
for key in aes signing; do
  path="$config/keys/$key"
  jq -n --arg key "$key" '{name:$key,version:1}' | e2e-bao "$ns" write "$path" -
  e2e-bao "$ns" write -force "$path/grants/e2e-external-transit"
done
e2e-bao "$ns" write -force "$config/keys/signing/grants/e2e-external-pki"
