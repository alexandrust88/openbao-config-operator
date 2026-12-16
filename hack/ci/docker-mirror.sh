#!/usr/bin/env bash
# Keep the original digest references. Docker falls back to Hub on cache misses.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || exit 1

mirror=https://mirror.gcr.io
config=/etc/docker/daemon.json
candidate=$(mktemp "${RUNNER_TEMP:?}/docker.XXXXXXXX")
trap 'rm -f "$candidate"' EXIT
{
    if sudo test -f "$config"; then
        sudo cat "$config"
    else
        echo '{}'
    fi
} | jq -e --arg mirror "$mirror" '."registry-mirrors" |= ([$mirror] + ((. // []) - [$mirror]))' > "$candidate"
sudo dockerd --validate --config-file "$candidate"
sudo install -m 0600 "$candidate" "$config"
sudo systemctl kill --kill-whom=main --signal=HUP docker.service
for _ in {1..15}; do
    if docker info --format '{{json .RegistryConfig.Mirrors}}' |
        jq -e --arg mirror "$mirror" 'any(.[]; rtrimstr("/") == $mirror)' >/dev/null; then
        exit 0
    fi
    sleep 1
done
echo 'Docker did not load the registry mirror' >&2
exit 1
