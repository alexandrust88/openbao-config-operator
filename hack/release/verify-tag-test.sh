#!/usr/bin/env bash
set -euo pipefail

check="$(cd "$(dirname "$0")" && pwd)/verify-tag.sh"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
head=$(git rev-parse HEAD)
objects=$(git rev-parse --path-format=absolute --git-path objects)
git init -q --bare "$tmp/repo"
cd "$tmp/repo"
export GIT_ALTERNATE_OBJECT_DIRECTORIES="$objects"
git update-ref --no-deref HEAD "$head"
git config user.name test
git config user.email signer@example.invalid
git config gpg.format ssh
ssh-keygen -q -t ed25519 -N '' -f "$tmp/signer"
ssh-keygen -q -t ed25519 -N '' -f "$tmp/other"
git config user.signingkey "$tmp/signer"
git tag -s v1.2.3 -m v1.2.3
git tag --no-sign -a v1.2.4 -m v1.2.4
git tag --no-sign v1.2.5
git update-ref refs/tags/v1.2.6 refs/tags/v1.2.3
git -c user.signingkey="$tmp/other" tag -s v1.2.7 -m v1.2.7
export RELEASE_SSH_PUBLIC_KEY
RELEASE_SSH_PUBLIC_KEY=$(cat "$tmp/signer.pub")
"$check" v1.2.3 "$head"

reject() {
  if "$check" "$@" >/dev/null 2>&1; then
    echo "expected tag rejection for $1" >&2
    exit 1
  fi
}
reject v1.2.4 "$head"
reject v1.2.5 "$head"
reject v1.2.6 "$head"
reject v1.2.7 "$head"
reject v1.2.3 "$(git rev-parse 'HEAD^{tree}')"
RELEASE_SSH_PUBLIC_KEY='' reject v1.2.3 "$head"
