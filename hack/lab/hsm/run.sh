#!/usr/bin/env bash
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true ]] || { echo 'HSM lab execution is restricted to GitHub Actions' >&2; exit 2; }
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
profile=${1:?usage: run.sh bouncyhsm|softhsm}
case "$profile" in bouncyhsm|softhsm) ;; *) exit 2 ;; esac
export LAB_HSM_IMAGE=example.com/obco-hsm:ci
export LAB_BOUNCY_IMAGE=example.com/obco-bouncyhsm:ci
echo "$profile: building pinned OpenBao and provider images in CI"
docker build --target openbao -f "$repo_root/hack/lab/hsm/dockerfile" -t "$LAB_HSM_IMAGE" "$repo_root/hack/lab/hsm"
# OpenBao registers the plugin by hash; take it from the binary in the image that is deployed.
LAB_PKCS11_PLUGIN_SHA=$(docker run --rm --entrypoint sha256sum "$LAB_HSM_IMAGE" /plugins/pkcs11)
export LAB_PKCS11_PLUGIN_SHA=${LAB_PKCS11_PLUGIN_SHA%% *}
"${KIND:-$repo_root/bin/kind}" load docker-image "$LAB_HSM_IMAGE" --name "${LAB_CONTEXT#kind-}"
if [[ $profile == bouncyhsm ]]; then
  docker build --target bouncyhsm -f "$repo_root/hack/lab/hsm/dockerfile" -t "$LAB_BOUNCY_IMAGE" "$repo_root/hack/lab/hsm"
  "${KIND:-$repo_root/bin/kind}" load docker-image "$LAB_BOUNCY_IMAGE" --name "${LAB_CONTEXT#kind-}"
fi
python3 "$repo_root/hack/lab/hsm/provider.py" "$profile"
