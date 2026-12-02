#!/usr/bin/env bash
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true ]] || { echo 'NetHSM lab execution is restricted to GitHub Actions' >&2; exit 2; }
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
export LAB_HSM_IMAGE=example.com/obco-nethsm:ci
docker build --target openbao -f "$repo_root/hack/lab/hsm/dockerfile" -t example.com/obco-hsm:ci "$repo_root/hack/lab/hsm"
docker build -f "$repo_root/hack/lab/nethsm/dockerfile" -t "$LAB_HSM_IMAGE" "$repo_root/hack/lab/nethsm"
# OpenBao registers the plugin by hash; take it from the binary in the image that is deployed.
LAB_PKCS11_PLUGIN_SHA=$(docker run --rm --entrypoint sha256sum "$LAB_HSM_IMAGE" /plugins/pkcs11)
export LAB_PKCS11_PLUGIN_SHA=${LAB_PKCS11_PLUGIN_SHA%% *}
"${KIND:-$repo_root/bin/kind}" load docker-image "$LAB_HSM_IMAGE" --name "${LAB_CONTEXT#kind-}"
python3 "$repo_root/hack/lab/nethsm/provider.py"
