#!/usr/bin/env bash
set -euo pipefail

tag=${1:?expected a release tag}
commit=${2:?expected a commit hash}
"$(dirname "$0")/check-version.sh" "$tag"
key=${RELEASE_SSH_PUBLIC_KEY:?configure the release SSH public key}
if [[ "$key" == *$'\n'* || ! "$key" =~ ^ssh-ed25519[[:blank:]]+([A-Za-z0-9+/=]+)([[:blank:]]|$) ]]; then
  echo "expected one Ed25519 public key in RELEASE_SSH_PUBLIC_KEY" >&2
  exit 1
fi
signers=$(mktemp)
trap 'rm -f -- "$signers"' EXIT
printf 'release namespaces="git" ssh-ed25519 %s\n' "${BASH_REMATCH[1]}" > "$signers"
# A valid signature alone does not bind the pushed ref name to the signed tag header.
signed=$(git -c gpg.ssh.allowedSignersFile="$signers" -c gpg.program=false -c gpg.x509.program=false \
  verify-tag --format='%(tag) %(type) %(object)' "refs/tags/$tag")
if [[ "$signed" != "$tag commit $commit" ]]; then
  echo "release tag must sign its exact name and the expected commit" >&2
  exit 1
fi
