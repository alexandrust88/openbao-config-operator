#!/usr/bin/env bash
# Install only the archive verified in this private directory, without a second registry lookup.
set -euo pipefail
helm=$1 repo=$2 chart=$3 version=$4 release=$5
shift 5
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
file="${chart##*/}-$version.tgz"
pins=$(dirname "$0")/charts.sha256
sha=$(awk -v file="$file" '$2 == file {print $1}' "$pins")
[[ $sha =~ ^[0-9a-f]{64}$ ]] || { echo "Missing or invalid SHA-256 for $file" >&2; exit 1; }
args=()
if [[ -n $repo ]]; then args=(--repo "$repo"); fi
"$helm" pull "$chart" "${args[@]}" --version "$version" --destination "$work"
(cd "$work" && printf '%s  %s\n' "$sha" "$file" | shasum -a 256 -c -)
"$helm" upgrade --install "$release" "$work/$file" "$@"
