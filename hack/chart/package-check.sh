#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
export HELM=${HELM:-bin/helm} YQ=${YQ:-bin/yq}
unset SIGN_KEYRING
mkdir -p .tmp
work=$(mktemp -d .tmp/package-check.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
name=openbao-config-operator
image=example.invalid/$name
digest=sha256:$(printf 'a%.0s' {1..64})

for version in 9.8.7-rc.1 9.8.7; do
  archive=$(hack/release/package-chart.sh "v$version" "$image" "$digest" "$work")
  echo "Checking release metadata for $archive"
  [[ $archive == "$work/$name-$version.tgz" ]]
  "$HELM" show chart "$archive" | "$YQ" -o=json '.annotations |= with_entries(
    select(.key == "artifacthub.io/crds" or .key == "artifacthub.io/crdsExamples" or
           .key == "artifacthub.io/images" or .key == "artifacthub.io/prerelease") | .value |= from_yaml)' > "$work/chart.json"
  jq -e --arg version "$version" --arg image "$image@$digest" '
    .version == $version and .appVersion == $version and
    (.annotations["artifacthub.io/prerelease"] == ($version | contains("-"))) and
    .annotations["artifacthub.io/images"] == [{name:"manager",image:$image,platforms:["linux/amd64","linux/arm64"]}]
  ' "$work/chart.json" >/dev/null || { echo "unexpected version, release channel or image metadata" >&2; exit 1; }
done

tar -tzf "$archive" > "$work/files"
if grep -Ev "^$name/(Chart[.]yaml|README[.]md|values[.]yaml|values[.]schema[.]json|[.]helmignore|templates/.*)$" "$work/files"; then
  echo "unexpected files in release archive" >&2
  exit 1
fi
tar -xzOf "$archive" "$name/values.schema.json" | cmp "charts/$name/values.schema.json" -

for plugins in true false; do
  "$HELM" template check "$archive" --set pluginKinds.enabled="$plugins" |
    "$YQ" -o=json 'select(.kind == "CustomResourceDefinition") |
      {"name":.metadata.name, "kind":.spec.names.kind, "group":.spec.group, "version":(.spec.versions[] | select(.storage) | .name)}' |
    jq -se 'select(length > 0) | sort_by(.name)' > "$work/$plugins.json"
done
jq -er --slurpfile all "$work/true.json" --slurpfile builtin "$work/false.json" '
  .annotations as $a |
  if ($a["artifacthub.io/crds"] | map({name,kind,version}) | sort_by(.name)) != ($all[0] | map(del(.group)))
    then error("Artifact Hub catalogue differs from the packaged CRDs")
  elif ($a["artifacthub.io/crdsExamples"] | map([.apiVersion,.kind]) | sort) !=
       ($builtin[0] | map([.group + "/" + .version,.kind]) | sort)
    then error("expected one Artifact Hub example per built-in kind")
  else "Verified \($all[0] | length) CRDs and \($builtin[0] | length) built-in examples" end
' "$work/chart.json"
