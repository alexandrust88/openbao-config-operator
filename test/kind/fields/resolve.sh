#!/usr/bin/env bash
set -euo pipefail

read_id() {
  e2e-bao "$REMOTE" read -field=id "identity/$1/name/field-$2"
}

accessor=$(e2e-bao "$REMOTE" auth list -format=json | jq -er '."e2e-field-auth/".accessor')
entity=$(read_id entity entity)
alternate=$(read_id entity alternate-entity)
group=$(read_id group group)
subgroup=$(read_id group subgroup)
external=$(read_id group external)
replacement=$(read_id group alternate-external)
method=$(kubectl -n "$NAMESPACE" get mfamethods.identity.obco.dev field-totp -o jsonpath='{.status.id}')
[[ $(e2e-bao "$REMOTE" read -field=name "identity/mfa/method/totp/$method") == field-totp ]]
jq -en --arg accessor "$accessor" --arg entity "$entity" --arg alternate "$alternate" \
  --arg group "$group" --arg subgroup "$subgroup" --arg external "$external" \
  --arg replacement "$replacement" --arg method "$method" \
  '$ARGS.named | select(all(.[]; length > 0) and .entity != .alternate and .external != .replacement)'
