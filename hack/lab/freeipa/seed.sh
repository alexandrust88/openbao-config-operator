#!/usr/bin/env bash
# Executed inside the disposable FreeIPA container. Input comes only from server.py.
set -euo pipefail
export KRB5CCNAME=FILE:/tmp/lab-admin.ccache
trap 'kdestroy' EXIT
IFS= read -r admin
printf '%s\n' "$admin" | kinit admin
unset admin
expiry=$(date -u -d tomorrow +%Y%m%d%H%M%SZ)
while read -r user password; do
  printf '%s\n' "$password" |
    ipa user-add "$user" --first Lab --last "$user" --password
  # Administrator-set passwords otherwise expire immediately and reject simple binds.
  ipa user-mod "$user" --password-expiration="$expiry" </dev/null
  if [[ "$user" != federation ]]; then
    ipa group-add "team-$user" --desc "OpenBao lab $user" </dev/null
    ipa group-add-member "team-$user" --users="$user" </dev/null
  fi
done
