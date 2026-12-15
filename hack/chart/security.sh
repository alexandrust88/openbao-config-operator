#!/usr/bin/env bash
# Scan the runtime resources. The separate schema validation job includes the CRDs.
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$(dirname "$0")/../.."
for profile in default scoped; do
  flags=(--namespace openbao-system --set crds.install=false)
  if [[ $profile == scoped ]]; then flags+=(--set 'watchNamespaces[0]=team-a' --set pluginKinds.enabled=true); fi
  manifest="$tmp/$profile.yaml"
  "${HELM:-helm}" template operator charts/openbao-config-operator "${flags[@]}" > "$manifest"
  echo "Checking $profile manager, service account, network policy and RBAC"
  "${YQ:-yq}" -o=json '.' "$manifest" | jq -s '.' > "$tmp/runtime.json"
  policy=(jq -e --arg profile "$profile" -f hack/chart/security.jq)
  "${policy[@]}" "$tmp/runtime.json" >/dev/null ||
    { echo "unexpected workload security or RBAC in $profile" >&2; exit 1; }

  for mutation in \
    '(.[] | select(.kind=="Deployment").spec.template.spec.containers[0].securityContext.privileged) = true' \
    '(.[] | select(.kind=="NetworkPolicy").spec.ingress) = [{}]' \
    '(.[] | select(.kind=="NetworkPolicy").spec.egress) = [{}]' \
    '(.[] | select(.kind=="NetworkPolicy").spec.podSelector.matchLabels) = {"wrong":"app"}' \
    '(.[] | select(.kind=="Deployment").spec.template.spec.serviceAccountName) = "default"' \
    '(.[] | select(.kind=="ClusterRole" and (.metadata.name | endswith("-manager"))).rules) += [{"apiGroups":["rbac.authorization.k8s.io"],"resources":["clusterroles"],"verbs":["escalate"]}]' \
    '(.[] | select(.kind=="ClusterRoleBinding").roleRef.name) = "cluster-admin"' \
    '(.[] | .rules[]? | select(.resources | index("secrets")).verbs) += ["delete"]'; do
    jq "$mutation" "$tmp/runtime.json" > "$tmp/negative.json"
    if cmp -s "$tmp/runtime.json" "$tmp/negative.json"; then
      echo "mutation did not change $profile: $mutation" >&2
      exit 1
    fi
    if "${policy[@]}" "$tmp/negative.json" >/dev/null; then
      echo "policy accepted a weakened $profile manifest: $mutation" >&2
      exit 1
    else
      [[ $? == 1 ]] || { echo "policy evaluation failed: $mutation" >&2; exit 1; }
    fi
  done

  # The policy above checks the chart's hostname topology spread instead of requiring a second placement rule.
  "${KUBE_LINTER:-kube-linter}" lint --exclude no-anti-affinity "$manifest"
  "${TRIVY:-trivy}" config --skip-check-update --skip-version-check --ignorefile /dev/null \
    --format json --output "$tmp/report.json" "$manifest"
  jq -e --arg profile "$profile" '
    [.Results[] | select(.Type == "kubernetes")] as $reports |
    [$reports[].Misconfigurations[]? | select(.Severity == "HIGH" or .Severity == "CRITICAL")
      | select(.ID != "KSV-0041" or $profile != "default" or
        (.Message | startswith("ClusterRole \u0027operator-openbao-config-operator-manager\u0027 ") | not))
      | {ID,Severity,Message}] as $errors |
    if ($reports | length) == 0 or ([$reports[].MisconfSummary.Successes] | add) < 1 then error("no Kubernetes checks ran")
    elif ($errors | length) > 0 then error($errors|tostring) else true end' "$tmp/report.json" >/dev/null
done
