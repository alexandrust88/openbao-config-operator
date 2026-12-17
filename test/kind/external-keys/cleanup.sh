#!/usr/bin/env bash
set -euo pipefail

result=0
for kind in transitkeys pkiissuers pkikeys; do
  kubectl -n e2e-external-keys delete "$kind.secrets.obco.dev" --all --ignore-not-found --timeout=3m || result=1
done
for ns in - e2e-external-child; do
  e2e-bao "$ns" secrets disable e2e-external-transit || result=1
  e2e-bao "$ns" secrets disable e2e-external-pki || result=1
  e2e-bao "$ns" delete sys/external-keys/configs/e2e-transit || result=1
done
e2e-bao - namespace delete e2e-external-child || result=1
e2e-bao - secrets disable e2e-external-backend || result=1
kubectl delete --ignore-not-found --timeout=2m -f platform.yaml || result=1
exit "$result"
