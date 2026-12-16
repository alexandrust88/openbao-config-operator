#!/usr/bin/env bash
# Adds the published LDAP and optional RADIUS plugins to a lab image without changing its existing plugins.
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
out=${1:-$repo_root/.tmp/lab/plugins}
mkdir -p "$out"
out=$(cd "$out" && pwd)
arch=$(lab_kubectl get nodes -o 'jsonpath={.items[0].status.nodeInfo.architecture}')
checksums="$repo_root/hack/lab/plugins/plugins.sha256"
case $arch in
  amd64) target=linux_amd64_v1 ;;
  arm64) target=linux_arm64_v8 ;;
  *) echo "Unsupported node architecture: $arch" >&2; exit 1 ;;
esac
base=${LAB_BAO_BASE_IMAGE:-$(lab_kubectl -n openbao get statefulset openbao -o 'jsonpath={.spec.template.spec.containers[?(@.name=="openbao")].image}')}
binaries=() licenses=() hashes=()
fetch_plugin() {
  local kind=$1 version=$2 digest=$3
  local name="openbao-plugin-$kind"
  local file="${name}_${target}.tar.gz"
  local archive="$out/$file"
  curl --fail --location --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 \
    "https://github.com/openbao/openbao-plugins/releases/download/$kind-$version/$file" -o "$archive"
  (cd "$out" && awk -v file="$file" '$2 == file { print; n++ } END { exit n != 1 }' "$checksums" | shasum -a 256 -c -)
  tar -xOf "$archive" "${name}_$target" >"$out/$name"
  tar -xOf "$archive" LICENSE >"$out/LICENSE.$kind"
  shasum -a 256 "$out/$name" | awk '{print $1}' >"$out/$digest.sha256"
  binaries+=("$name")
  licenses+=("LICENSE.$kind")
  hashes+=("$digest.sha256")
}
fetch_plugin auth-ldap v0.2.0 auth
fetch_plugin secrets-ldap v0.1.1 secrets
if [[ ${LAB_RADIUS:-false} == true ]]; then
  fetch_plugin auth-radius v0.2.0 radius
fi
plugin_sha=$(cd "$out" && cat "${hashes[@]}" | shasum -a 256 | awk '{print $1}')
license_sha=$(cd "$out" && cat "${licenses[@]}" | shasum -a 256 | awk '{print $1}')
# Recover the source image from our own labels, rather than layering on an existing lab image.
# Old unlabelled images migrate once; subsequent runs preserve the same image and pod revision.
label() { docker image inspect "$1" --format "{{index .Config.Labels \"$2\"}}" 2>/dev/null || true; }
image=
original_base=$(label "$base" io.openbaoconfig.lab.ldap.base)
if [[ -n $original_base && $original_base != '<no value>' ]]; then
  if [[ $(label "$base" io.openbaoconfig.lab.ldap.sha256) == "$plugin_sha" &&
        $(label "$base" io.openbaoconfig.lab.ldap.license-sha256) == "$license_sha" &&
        $(label "$base" io.openbaoconfig.lab.ldap.format) == 1 ]]; then
    image=$base
  fi
  base=$original_base
fi
if [[ -z ${image:-} ]]; then
  image="example.com/obco-lab-ldap:$(printf '%s\n%s\n%s\n%s\n' "$base" "$plugin_sha" "$license_sha" labeled-v1 | shasum -a 256 | cut -c1-64)"
  cat >"$out/Dockerfile" <<DOCKERFILE
ARG BASE_IMAGE=$base
FROM \$BASE_IMAGE
COPY --chmod=0555 ${binaries[*]} /plugins/
COPY --chmod=0444 ${licenses[*]} /plugins/
DOCKERFILE
  docker build --build-arg "BASE_IMAGE=$base" --label "io.openbaoconfig.lab.ldap.base=$base" \
    --label "io.openbaoconfig.lab.ldap.sha256=$plugin_sha" \
    --label "io.openbaoconfig.lab.ldap.license-sha256=$license_sha" \
    --label io.openbaoconfig.lab.ldap.format=1 -t "$image" "$out"
else
  echo "Reusing verified plugin image $image"
fi
"${KIND:-$repo_root/bin/kind}" load docker-image "$image" --name "${LAB_CONTEXT#kind-}"
printf '%s\n' "$image" >"$out/image"
echo "Lab plugins loaded into $image"
