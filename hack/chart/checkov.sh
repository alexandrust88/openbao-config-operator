#!/usr/bin/env bash
# Scan both chart profiles with the pinned CI image or a local checkov executable.
set -euo pipefail

cd "$(dirname "$0")/../.."
base=${RUNNER_TEMP:-$PWD/.tmp}
mkdir -p "$base"
work=$(mktemp -d "$base/checkov.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

scan() {
  local profile=$1 status=0
  shift
  local manifest="$work/$profile.yaml" report="$work/$profile.json"
  bin/helm template openbao-config-operator charts/openbao-config-operator --namespace obco-system "$@" > "$manifest"
  local cmd=(checkov)
  if [[ -n ${CHECKOV_IMAGE:-} ]]; then
    cmd=(docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges
      -v "$manifest:/scan.yaml:ro" "$CHECKOV_IMAGE")
    manifest=/scan.yaml
  fi
  "${cmd[@]}" --skip-download --framework kubernetes -f "$manifest" -o json > "$report" || status=$?
  if (( status > 1 )); then
    echo "Checkov failed on $profile (exit $status)" >&2
    return "$status"
  fi
  # The source chart has no release digest, defaults to IfNotPresent, uses a Kubernetes token and omits CPU limits.
  jq -er --arg profile "$profile" --argjson status "$status" '
    def exception:
      .resource == "Deployment.obco-system.openbao-config-operator" and
      (.check_id == "CKV_K8S_15" or .check_id == "CKV_K8S_38" or .check_id == "CKV_K8S_43" or .check_id == "CKV_K8S_11");
    def scanned($resource): any(.results.passed_checks[]; .resource == $resource);
    if .check_type != "kubernetes" or .summary.passed <= 0 or .summary.parsing_errors != 0 or .summary.skipped != 0 or
       .summary.failed != (.results.failed_checks | length) or (.summary.failed > 0) != ($status == 1) or
       (scanned("Deployment.obco-system.openbao-config-operator") | not) or
       ($profile == "scoped" and ((scanned("Role.team-a.openbao-config-operator-manager") and
                                  scanned("Role.team-b.openbao-config-operator-manager")) | not))
    then error("incomplete Checkov scan for " + $profile) end |
    [.results.failed_checks[] | select(exception | not) | [.check_id, .resource, .check_name]] as $unexpected |
    if ($unexpected | length) > 0 then error($profile + " failed: " + ($unexpected | tojson)) end |
    "\($profile): \(.summary.passed) checks passed, \(.summary.failed) manager exceptions"
  ' "$report"
}

scan default
scan scoped --set 'watchNamespaces={team-a,team-b}'
