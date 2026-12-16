#!/usr/bin/env bash
# The single-node kind cluster pulls pod images through containerd, independently of Docker.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || exit 0
[[ ${1:-} =~ ^[a-z0-9][a-z0-9-]*$ ]] || exit 1
docker exec -i "$1-control-plane" sh -ec '
    mkdir -p /etc/containerd/certs.d/docker.io
    cat > /etc/containerd/certs.d/docker.io/hosts.toml
' <<'TOML'
server = "https://registry-1.docker.io"
[host."https://mirror.gcr.io"]
  capabilities = ["pull"]
TOML
