#!/usr/bin/env bash
set -euo pipefail
: "${controller:?}" "${other:?}" "${unmatched:?}" "${image:?}" "${tag:?}" "${release:?}" "${policy:?}"

# Webhook registration and policy changes propagate asynchronously.
check_admission() {
  local ref=$1 expected=$2 result deadline=$((SECONDS + 120))
  while (( SECONDS < deadline )); do
    if result=$(kubectl --request-timeout=45s -n obco-system run manager --image="$ref" --restart=Never --dry-run=server -o json 2>&1); then
      if [[ $expected == allow ]] && jq -e --arg ref "$ref" '
        .kind == "Pod" and .metadata.namespace == "obco-system" and
        (.spec.containers | length == 1 and .[0].image == $ref)' <<<"$result" >/dev/null; then
        echo "allowed $ref"
        return
      fi
      result="unexpected admission or mutated image"
    elif [[ $expected != allow && $result == *"denied the request"* && $result =~ $expected &&
            ! $result =~ timeout|timed.out|connection.refused|Too.Many.Requests|rate.limit|context.deadline|no.such.host|transport.error|connection.reset|TLS.handshake|[45][0-9][0-9].(Bad|Unauthorized|Forbidden|Internal|Service) ]]; then
      echo "denied $ref ($expected)"
      return
    fi
    sleep 3
  done
  echo "expected $expected for $ref" >&2
  exit 1
}

# A completed rollout can precede API server connectivity to the policy webhook.
install_policy() {
  local policy=$1 result deadline=$((SECONDS + 120)) webhook_suffix=.clusterimagepolicy.sigstore.dev
  if [[ $controller == kyverno ]]; then webhook_suffix=-policy.kyverno.svc; fi
  until result=$(kubectl apply --request-timeout=30s -f "$policy" 2>&1); do
    echo "$result" >&2
    if [[ $result != *'failed calling webhook "'*"$webhook_suffix\""* ||
          ! $result =~ connection.refused|no.endpoints.available|context.deadline.exceeded|i/o.timeout ]] ||
        (( SECONDS >= deadline )); then
      return 1
    fi
    sleep 3
  done
  echo "$result"
}

case ${1:?} in
  unmatched)
    check_admission "$other" "$unmatched"
    if [[ $controller == kyverno ]]; then check_admission "$image:$tag" "$unmatched"; fi
    ;;
  allow)
    install_policy "$policy"
    check_admission "$release" allow
    ;;
  sbom|provenance|identity)
    case $1 in
      sbom) mutation='s|https://spdx.dev/Document|https://example.invalid/missing-sbom|' ;;
      provenance) mutation='s|https://slsa.dev/provenance/v1|https://example.invalid/missing-provenance|' ;;
      identity) mutation='s|/release.yml@|/other.yml@|' ;;
    esac
    mutated=$(mktemp)
    trap 'rm -f -- "$mutated"' EXIT
    sed "$mutation" "$policy" >"$mutated"
    if cmp -s "$mutated" "$policy"; then echo "no change for $1" >&2; exit 1; fi
    install_policy "$mutated"
    check_admission "$release" "${!1}"
    ;;
  *) exit 2 ;;
esac
