#!/usr/bin/env bash
# The export job supplies only SBOMs authenticated against an immutable GitHub release.
set -euo pipefail

cd "${RUNNER_TEMP:?}/sboms"
case ${1:-} in
  dependency-track)
    [[ ${DTRACK_URL:?} == https://* && -n ${DTRACK_API_KEY:?} ]]
    for file in *.cdx.json; do
      jq -e '.bomFormat == "CycloneDX" and (.components | length > 0)' "$file" >/dev/null
      project="openbao-config-operator-${file%.cdx.json}"
      printf 'X-Api-Key: %s\n' "$DTRACK_API_KEY" |
        curl -fsS --max-time 120 --header @- --form-string autoCreate=true \
          --form-string "projectName=$project" --form-string "projectVersion=${TAG:?}" \
          --form "bom=@$file" "${DTRACK_URL%/}/api/v1/bom" |
        jq -e '.token | type == "string" and length > 0' >/dev/null
      echo "Dependency-Track queued $project $TAG"
    done
    ;;
  guac)
    [[ ${GUAC_GQL_URL:?} == https://* && -n ${GUAC_TOKEN:?} ]]
    for file in *.spdx.json; do
      jq -e '.spdxVersion == "SPDX-2.3" and (.packages | length > 0)' "$file" >/dev/null
      # guacone can exit zero after logging ingestion errors.
      printf 'Authorization: Bearer %s\r\n\r\n' "$GUAC_TOKEN" |
        "$RUNNER_TEMP/guacone" collect files --gql-addr "$GUAC_GQL_URL" --header-file /dev/stdin "$file" 2>&1 |
        grep -F 'completed ingesting 1 documents of 1' >/dev/null
      echo "GUAC ingested $file"
    done
    ;;
  *) exit 2 ;;
esac
