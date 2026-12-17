#!/usr/bin/env bash
set -euo pipefail

# Keep the platform connection until the managed namespaces have been removed.
kubectl -n e2e-tenant-b delete --ignore-not-found --timeout=2m \
  aclpolicies.sys.obco.dev/via-borrowed-sa kvsecrets.secrets.obco.dev/foreign-secret baoconnections.core.obco.dev/borrowed-sa
kubectl delete --ignore-not-found --timeout=2m -f tenants.yaml
kubectl -n e2e-platform delete baonamespaces.sys.obco.dev tenant-a tenant-b --ignore-not-found --timeout=3m
kubectl delete --ignore-not-found --timeout=3m -f platform.yaml
for ns in tenant-a tenant-b; do
  e2e-eventually e2e-bao-absent - "sys/namespaces/$ns"
done
remaining=$(kubectl get namespace e2e-platform e2e-tenant-a e2e-tenant-b --ignore-not-found -o name)
test -z "$remaining"
