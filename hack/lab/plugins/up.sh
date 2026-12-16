#!/usr/bin/env bash
# Enable the published LDAP binaries on every disposable raft pod before registering them.
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
"$repo_root/hack/lab/bootstrap.sh"
if [[ ${LAB_PLUGINS_INSTALLED:-false} != true ]]; then
  "$repo_root/hack/lab/plugins/build-image.sh"
  python3 "$repo_root/hack/lab/plugins/rollout.py"
fi
python3 "$repo_root/hack/lab/plugins/install.py"
