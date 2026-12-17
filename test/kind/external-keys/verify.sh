#!/usr/bin/env bash
set -euo pipefail

ns=${1:?}
backend=e2e-external-backend
transit=e2e-external-transit
pki=e2e-external-pki
input=$(printf 'external regression %s' "$ns" | base64)

roundtrip() {
  local target=$1 mount=$2 ciphertext signature
  ciphertext=$(e2e-bao "$target" write -field=ciphertext "$mount/encrypt/aes" plaintext="$input")
  signature=$(e2e-bao "$target" write -field=signature "$mount/sign/signing" input="$input")
  test "$(e2e-bao "$target" write -field=plaintext "$mount/decrypt/aes" ciphertext="$ciphertext")" = "$input"
  test "$(e2e-bao "$target" write -field=valid "$mount/verify/signing" input="$input" signature="$signature")" = true
  if [[ $mount != "$backend" ]]; then
    test "$(e2e-bao - write -field=plaintext "$backend/decrypt/aes" ciphertext="$ciphertext")" = "$input"
    test "$(e2e-bao - write -field=valid "$backend/verify/signing" input="$input" signature="$signature")" = true
  fi
}

case ${2:?} in
  consumer)
    roundtrip "$ns" "$transit"
    key_id=$(e2e-bao "$ns" read -field=key_id "$pki/key/external")
    test -n "$key_id"
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    e2e-bao - read -format=json "$backend/keys/signing" | jq -er '.data.keys["1"].public_key' |
      openssl pkey -pubin -outform DER >"$work/provider.der"
    e2e-bao "$ns" read -field=certificate "$pki/issuer/external-root" >"$work/ca.pem"
    openssl x509 -in "$work/ca.pem" -pubkey -noout |
      openssl pkey -pubin -outform DER >"$work/issuer.der"
    cmp "$work/provider.der" "$work/issuer.der"
    e2e-bao "$ns" write "$pki/roles/external" issuer_ref=external-root allowed_domains=example.test allow_subdomains=true max_ttl=15m
    e2e-bao "$ns" write -field=certificate "$pki/issue/external" common_name=app.example.test ttl=5m >"$work/leaf.pem"
    openssl verify -purpose sslserver -verify_hostname app.example.test -CAfile "$work/ca.pem" "$work/leaf.pem"
    ;;
  provider)
    for key in aes signing; do
      e2e-eventually e2e-bao-absent "$ns" "$transit/keys/$key"
      test "$(e2e-bao - read -field=name "$backend/keys/$key")" = "$key"
    done
    for path in "$pki/issuer/external-root" "$pki/key/external"; do
      if result=$(e2e-bao "$ns" read "$path" 2>&1); then exit 1; fi
      [[ $result == *"No value found at"* || $result == *"unable to find PKI"* ]]
    done
    roundtrip - "$backend"
    ;;
  *) exit 2 ;;
esac
