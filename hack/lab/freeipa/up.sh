#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
if [[ ${LAB_FREEIPA_READY:-} != true ]]; then
  python3 -B "$repo_root/hack/lab/freeipa/server.py" up
fi

if [[ ${LAB_PLUGINS_INSTALLED:-} != true && ${LAB_LDAP_INSTALLED:-} != true ]]; then
  "$repo_root/hack/lab/plugins/build-image.sh"
  python3 -B "$repo_root/hack/lab/plugins/rollout.py"
fi
