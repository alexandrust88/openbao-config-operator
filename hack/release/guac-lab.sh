#!/usr/bin/env bash
# The official image includes guacgql, guacone and wget. Only container loopback is needed.
set -euo pipefail

sbom=${1:?expected the verified release amd64 SPDX asset}
[[ ${GUAC_IMAGE:?} =~ @sha256:[a-f0-9]{64}$ ]]
inventory=inventory/releases.json
sha=$(jq -er '.releases[.fixture].amd64SpdxSha256' "$inventory")
[[ $sha =~ ^[0-9a-f]{64}$ ]]
echo "$sha  $sbom" | shasum -a 256 -c
expected=$(jq -ce '
  [.packages[].externalRefs[]?.referenceLocator |
    select(startswith("pkg:golang/github.com/openbao/openbao/api/"))] as $bao |
  [.packages[].externalRefs[]?.referenceLocator |
    select(startswith("pkg:golang/sigs.k8s.io/controller-runtime@"))] as $runtime |
  select(($bao | length) > 0 and ($runtime | length) > 0) | $bao + $runtime' "$sbom")
chmod a+r "$sbom"
container=$(docker run --detach --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user 65532:65532 --env HOME=/tmp --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
  --mount "type=bind,src=$sbom,dst=/guac/operator.spdx.json,readonly" \
  "$GUAC_IMAGE" /opt/guac/guacgql --gql-backend keyvalue --kv-store memmap --gql-listen-port 8080)
trap 'docker rm --force "$container" >/dev/null' EXIT

endpoint=http://127.0.0.1:8080
for attempt in {1..15}; do
  if docker exec "$container" wget -qO- "$endpoint/healthz" >/dev/null; then
    break
  fi
  if [[ $attempt == 15 ]]; then
    docker logs "$container" >&2
    exit 1
  fi
  sleep 1
done

dependencies() {
  local request
  request=$(jq -ce '.repository | split("/") as [$owner, $name] | {query: "{
    IsDependency(isDependencySpec: {package: {type:\"golang\", namespace:\("github.com/" + $owner | tojson), name:\($name | tojson)}}) {
      dependencyPackage { namespaces { names { versions { purl } } } }
    }
  }"}' "$inventory")
  docker exec "$container" wget -qO- --header='Content-Type: application/json' --post-data="$request" "$endpoint/query" |
    jq -ce 'select(.errors == null) | [.data.IsDependency[].dependencyPackage.namespaces[].names[].versions[].purl] | unique'
}

test "$(dependencies)" = '[]'
docker exec "$container" /opt/guac/guacone collect files --gql-addr "$endpoint/query" /guac/operator.spdx.json
dependencies | jq -er --argjson expected "$expected" '
  if ($expected - . | length) == 0
  then "Verified OpenBao API and controller-runtime among \(length) operator dependencies"
  else error("missing operator dependency edges after ingestion") end'
