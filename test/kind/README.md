# Kind regression with Chainsaw

Run `make test-e2e` from the repository root. This target refuses to replace an
existing cluster. Use `make test-e2e-run` with a dedicated disposable kind cluster
to keep the node, or set `E2E_KEEP=true` with that target to retain the Helm
release and OpenBao too. The runner refuses a cluster with existing `e2e-*`,
`openbao` or `openbao-config-operator` namespaces or the `openbao-e2e-auth-delegator`
binding. Remove the disposable cluster with `make cleanup-test-e2e` before rerunning
a retained installation.

The [runner](../../hack/e2e/run.sh) obtains the kubeconfig from kind, provisions
TLS and raft, then installs the [operator values](operator-values.yaml) with
the locally built image. CI reuses the loaded image and cluster for the live kit.
Run the suite through the runner so its namespace checks and private credentials
are available. The tests delete pods, mounts, keys and namespaces.

| Scenario | What it verifies |
| --- | --- |
| [Core](core/chainsaw-test.yaml) | TLS, manager security, tenant login, write count, drift, failover and KV history destruction |
| [Fields](fields/chainsaw-test.yaml) | Root and child identity mappings, MFA, OIDC, admission, grants and role-scoped quotas |
| [Isolation](isolation/chainsaw-test.yaml) | Tenant write boundaries, rejected references, cached login revocation and re-admission |
| [Ownership](ownership/chainsaw-test.yaml) | Contention between typed policies and generic endpoints |
| [Lifecycle](lifecycle/chainsaw-test.yaml) | Adoption, orphaning, guarded deletion, remounts and namespace removal |
| [External keys](external-keys/chainsaw-test.yaml) | Root and child Transit and PKI consumers of a separate Transit provider |

## Add a regression

Add a named step to a scenario or create a sibling directory with a
`chainsaw-test.yaml`. Keep desired resources in YAML. Bind generated IDs at
runtime and assert the resulting OpenBao state independently of Kubernetes
readiness. Use `e2e-bao - read PATH` at root and `e2e-bao CHILD read PATH` in
a child. Only `e2e-bao-absent` treats an explicit missing path as success.

Create connections before dependents so reverse cleanup keeps authentication
available to finalizers. If the scenario uses `skipDelete`, register cleanup
for the resources it owns. The report checker compares JUnit with the declared
steps and scenario counts. Local reports are written to `.tmp/e2e/junit.xml`.

For continuous reconciliation by Flux or Argo CD, use the [GitOps lab](../../gitops/).
The regression suite owns its fixtures directly to keep drift and deletion
observable until the operator responds.
