#!/usr/bin/env bash
set -euo pipefail

cache=${SCHEMA_CACHE:-$PWD/.tmp/kubeconform}
mkdir -p "$cache" "${RUNNER_TEMP:-$PWD/.tmp}"
work=$(mktemp -d "${RUNNER_TEMP:-$PWD/.tmp}/manifests.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
k8s=8f3a9bddccbbf525cf0ec3580f752659011e1fa8
catalog=c8d113b36f975e6aa942b34a80a2074d242dea08
chart=${CHART_DIR:-charts/openbao-config-operator}
"${KUSTOMIZE:-bin/kustomize}" build config/default > "$work/kustomize.yaml"
for minor in {31..37}; do
  version="1.$minor.0"
  echo "Validating Kubernetes $version"
  render=("${HELM:-bin/helm}" template openbao-config-operator "$chart" --namespace openbao-config-operator --kube-version "$version")
  "${render[@]}" > "$work/default.yaml"
  "${render[@]}" --set 'watchNamespaces[0]=team-a,watchNamespaces[1]=team-b' \
    --set pluginKinds.enabled=true,serviceMonitor.enabled=true,prometheusRule.enabled=true > "$work/scoped.yaml"
  for kind in ServiceMonitor PrometheusRule; do
    grep -qx "kind: $kind" "$work/scoped.yaml" || { echo "missing $kind" >&2; exit 1; }
  done
  # The upstream schema set omits the CRD definition itself. The kind job validates it with the API server.
  "${KUBECONFORM:-bin/kubeconform}" -strict -summary -cache "$cache" -kubernetes-version "$version" \
    -skip apiextensions.k8s.io/v1/CustomResourceDefinition \
    -schema-location "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/$k8s/{{.NormalizedKubernetesVersion}}-standalone-strict/{{.ResourceKind}}{{.KindSuffix}}.json" \
    -schema-location "https://raw.githubusercontent.com/datreeio/CRDs-catalog/$catalog/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
    "$work"/*.yaml
done
if [[ -n ${PLUTO:-} ]]; then
  hack/chart/pluto.sh "$work"
fi
