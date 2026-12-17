#!/usr/bin/env bash
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export PATH="$tmp:$PATH" RUNNER_TEMP="$tmp" GITHUB_SHA=fixture
mkdir "$tmp/published"
for arch in amd64 arm64; do
  echo "published-$arch" > "$tmp/published/sbom-$arch.spdx.json"
done
cat > "$tmp/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
while [ $# -gt 0 ]; do
  case "$1" in
    --platform) arch=${2#linux/} ;;
    --output) dest=${2#type=docker,dest=} ;;
  esac
  shift
done
echo "$arch" > "$dest"
STUB
cat > "$tmp/syft" <<'STUB'
#!/usr/bin/env bash
set -eu
arch=$(cat "${2#docker-archive:}")
[ "${FAIL_ARCH:-}" != "$arch" ] || exit 1
for arg in "$@"; do
  if [[ $arg == spdx-json=* ]]; then
    echo '{"packages":[{"name":"stdlib"},{"name":"golang.org/x/net"}]}' > "${arg#spdx-json=}"
    echo "$arch" >> "$RUNNER_TEMP/seen"
  fi
done
STUB
chmod +x "$tmp/docker" "$tmp/syft"
script=$(dirname "$0")/scan-inputs.sh
for event in schedule workflow_dispatch workflow_run pull_request; do
  GITHUB_EVENT_NAME=$event "$script"
  for arch in amd64 arm64; do
    file="sbom-$arch.spdx.json"
    grep -qx "published-$arch" "$tmp/published/$file"
    if [ "$event" = pull_request ]; then
      grep -qx "$arch" "$tmp/seen"
      jq -e '.packages | length == 2' "$tmp/rescan/$file" >/dev/null
    else
      cmp "$tmp/published/$file" "$tmp/rescan/$file"
    fi
  done
  rm -r "$tmp/rescan"
done
if GITHUB_EVENT_NAME=pull_request FAIL_ARCH=arm64 "$script"; then
  echo 'expected arm64 inventory generation to fail' >&2
  exit 1
fi
