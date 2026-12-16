#!/usr/bin/env bash
# A Docker image ID identifies the local config, not a registry manifest digest.
set -euo pipefail
image=${1:?expected a local repository:tag}
id=$(docker image inspect --format '{{.Id}}' "$image")
[[ $id =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "invalid Docker image ID" >&2; exit 1; }
ref="${image%:*}:${id#sha256:}"
docker tag "$id" "$ref"
printf '%s\n' "$ref"
