---
description: "Understand what unit, integration, live-kit, conformance and user-flow tests prove about OpenBao Config Operator."
---

# Verification guide

This page is for contributors working in a clone. It says what each check proves and what it does
not. Run the narrowest check that proves a change first, then widen. Report the commands you ran
and their results; a skipped test is not a pass.

[Choose an integration lab](../tutorials/local-lab.md#choose-a-scenario) for user and workload tests.
For provider-backed keys, use the [crypto lab workflow](labs/crypto-lab.md).
The [coverage ledger](labs/coverage-gaps.md) distinguishes field presence, adapter tests and live assertions.

## When checks run

| Event | Automatic checks |
| --- | --- |
| Push to a feature branch | Gitleaks audits the pushed commits, even without an open pull request. |
| Pull request | Secret and dependency scanning, CodeQL, title validation and the checks selected below. The Pages and conformance jobs report whether they found work. |
| Merge to `main` | Full core CI, kind e2e, conformance, CodeQL, OSV, secret scanning and release preparation. Workflow checks, chart compatibility and Pages builds depend on changed files. |
| Nightly | Unit tests, namespaces, live kit, browser harness, kind e2e, integration with the race detector, full conformance, all [integration lab profiles](../tutorials/local-lab.md#choose-a-scenario), vulnerability checks, a full Git history scan for secrets and published release rescanning. |
| Weekly | HSM and PKI profiles, GitOps, fuzzing, load, Helm lifecycle and workflow audits, admission and SBOM ingestion. Hosted OIDC runs only when enabled on protected `main`. |
| Signed release tag | Tag verification, core tests, integration, kind e2e, generated files, API and docs examples, chart checks, OSV, Govulncheck and Gitleaks before publication. The release omits the separate namespace, live-kit and browser suites. |
| Published release | Independent signature, provenance and SBOM checks, chart installation on kind, admission tests and Pages publication. Daily rescans do not create a cluster. |

### Pull request selection

The [selector](../../hack/ci/regression.py) compares the tested merge commit with the
pull request base. It counts both paths of a rename and combines checks across files.
Missing comparison data or an unrecognized path selects the full core suite.
The selector never grants exceptions based on the author or pull request title.

| Change | Selected work |
| --- | --- |
| Operator, API or shared build code | Full core regression. Conformance measures affected kinds. Individual labs also watch their own controllers and fixtures. |
| Go modules or toolchain | Full core regression. |
| Database image | The affected lab, lint and manifest examples. A shared database helper selects every database profile. A change to the PostgreSQL fixture used by kind also selects e2e. |
| Browser dependencies | The browser harness and affected identity profiles. Hosted provider credentials stay off PR runners. |
| Helm chart | Chart validation, generation checks, compatibility, lifecycle and kind e2e. |
| Docs | Pages build and example checks. Documentation scripts also receive shell lint. |
| Workflow or dependency bot configuration | Workflow validation, dependency ownership and permission tests. CI routing changes run full core regression. |
| Isolated Syft pin | Validate the source inventory in both SBOM formats. Helm or kubeconform pins instead select chart checks. |

The integration and e2e results check that the execution job matched the selection.
The [PR gates](../maintainers/github-settings.md#migrate-required-checks-in-stages)
also reject missing jobs, unexpected skips and failed selectors.
Review the job summary for the selected names. To reproduce the selector locally on a
GitHub PR merge commit, set `BASE` to the verified base SHA and run the following.

```bash
GITHUB_EVENT_NAME=pull_request GITHUB_REF=refs/pull/1/merge BASE="${BASE:?set the base SHA}" python3 hack/ci/regression.py
python3 -B -m unittest discover -s hack/ci
python3 -B hack/ci/lab-profiles-test.py
python3 -B -m unittest discover -s hack/github
```

## Canonical checks

| Command | What it proves | Limits |
| --- | --- | --- |
| `make fmt-check` | Go sources are gofmt-formatted | Does not assess behaviour |
| `make vet` | `go vet` finds no suspicious constructs | Not a substitute for tests |
| `make lint-config lint` | The golangci-lint configuration is valid and the sources pass it, including the module plugins from `.custom-gcl.yml` | Linter findings are not runtime evidence |
| `make test-unit` | Unit tests that need no control plane pass: engine compare and reconcile logic, adapter `Desired` and `FieldSpec` rules, client behaviour | No Kubernetes API server or CRD validation. OpenBao client tests can start a local `bao server -dev` |
| `make test` | Unit and envtest tests pass, including CEL and OpenAPI validation of the generated CRDs against a real API server | No controllers running in a cluster. Client and connection tests use a local `bao server -dev` when available |
| `make test-integration` | Each builtin kind against a real `bao server -dev` and envtest: create, steady state without a write, drift repair, delete per policy | Dev mode only: in-memory storage, root token, one node, no TLS. Missing `bao` or envtest binaries cause a local skip or a CI failure |
| `make manifests generate chart-sync samples` | CRDs, RBAC, deepcopy code, the chart copies and `examples-generated/` can be regenerated | Does not prove the generated output was committed |
| `make verify-generated` | Regenerating changes nothing tracked under `api`, `config`, `charts` and `examples-generated`, and leaves no untracked generated file | Requires a Git checkout; regenerates every package, so run it only when you own the whole tree |
| `make govulncheck` | No known vulnerability is reachable from the code | Only covers vulnerabilities in the Go vulnerability database |
| `hack/chart/security.sh` and `hack/chart/checkov.sh` | [Rendered chart security checks](../security/ci-security.md) on default and namespace-scoped installs, including negative RBAC and container mutations | Effective permissions and admission require the kind tests |
| `make helm-lint` | The chart lints in strict mode and renders with default values | Does not install the chart |
| `make validate-manifests` | Kubeconform checks Kustomize, default Helm and a two-namespace install with plugins and monitoring against Kubernetes 1.31–1.37. CI also runs Pluto | The kind API server validates the CRD definitions separately. Static checks do not establish runtime support |
| `make mod-check` | `go.mod` and `go.sum` are tidy, and every downloaded module matches `go.sum` | Does not check for known vulnerabilities |
| `make test-docs` | Every manifest in `examples/`, `examples-generated/`, the docs includes and complete YAML blocks on docs pages passes a server-side dry run with strict field validation against envtest with the CRDs, and every snippet include exists | No OpenBao; the commands on the tutorial pages run only in the e2e workflow |
| `make check` | `fmt-check`, `vet`, `mod-check`, `lint`, `test`, `test-docs`, `verify-generated`, `api-coverage`, `helm-lint` and `validate-manifests`: the fast subset of the pull request gate | Starts no cluster; `test` starts `bao server -dev` for a few packages when `bao` is available; leaves out integration, namespaces, live kit, conformance, chart unit tests and e2e |
| `make api-coverage` | Every writable path of each OpenAPI snapshot in `api-coverage/` (2.6 and 2.7) has exactly one class with a reason, every typed kind named there has a CRD, and `docs/api-coverage.md` is regenerated; CI fails when the report changes | Path level only: a new request field on a typed path is not detected ([BL-014](backlog.md#bl-014-detect-openbao-api-changes-automatically)) |
| `make test-samples` | Every generated sample in `examples-generated/` passes server-side validation, CEL included, against envtest with the real CRDs | No OpenBao; not run by a CI workflow, but `make test-docs` (CI job `docs-examples`) dry-runs the same samples |
| `make helm-unittest` | The chart's unit tests in `charts/openbao-config-operator/tests` pass: CRDs, deployment, RBAC, plugin kinds and resources render as asserted | Rendering only; no install. CI installs the helm-unittest plugin before this step; locally install it yourself |
| `make test-namespaces` | Every built-in kind through each connection mode (root, child through `spec.openbaoNamespace`, connection based in a child, AppRole login inside a child) against one `bao server -dev` per mode and the manager built from `./cmd`; logins pointed outside their namespace are refused without a write, and the audit log shows where each object was written | Dev mode only; skips locally without `bao` (fails in CI) |
| `make test-conformance` | Checks built-in kinds for no writes after a further drift pass and tests eligible top-level optional fields by setting and removing them against `bao server -dev` and the manager built from `./cmd` | A pull request measures only the kinds it touches (`hack/ci/conformance-kinds.sh`); push to `main`, the nightly run and a manual run measure every kind. Kinds in `test/conformance/exceptions.yaml` are `n/a` for the named test. Rejected mutations and fields without usable values are reported separately; this is not independent readback of every spec leaf |
| `make test-livekit` | The live kit in `examples/live` renders with kustomize, built-in examples contain counted spec fields or documented omissions, every rendered object passes server-side validation, and the root and child overlays reach `Ready` against `bao server -dev` | Logins are rewritten to AppRole; CRL URLs point at a controlled local HTTP fixture, and plugin checksums match locally built test binaries. Does not exercise Kubernetes auth; runs on selected pull requests. Explicit prerequisite exceptions are not live passes |
| `make test-e2e` | In a disposable kind cluster, installs the Helm chart and a three-node self-initialising OpenBao Raft cluster with TLS and PVCs; exercises Kubernetes authentication, configuration writes, drift repair, source Secret rotation, steady state and deletion; verifies Orphan versus Delete in root and child namespaces, nested OpenBao namespace teardown, auth-mount removal and recovery, and Kubernetes namespace cleanup; checks TLS rejection, active-Service routing, OpenBao pod replacement with retained PVC/data, and manager leader failover | Needs Docker, kubectl and Helm on the `PATH`; the Makefile downloads kind. This command runs the focused Go suite, including the two-tenant isolation test; the CI workflow also runs `test/livekit/kind.sh` across connection modes and the quickstart, tutorial and uninstall scripts (`hack/docs/`). A compiled suite is not evidence of a successful cluster run |
| `go test ./<package> -run '^$' -fuzz '^<FuzzTest>$' -fuzztime 1m` | The fuzz targets hold for generated input: OpenBao paths, login paths and namespaces (`internal/openbao`), JWT audience parsing (`internal/connection`), the ownership path, field comparison and write-only hashing (`internal/engine`), and import names (`internal/importer`) | Seed corpora run in `make test`; the weekly and on-demand fuzz workflow explores new inputs |

## Run the kind regression with Chainsaw

Run `make chainsaw-lint` before starting kind. It checks the schemas and loads all
suites and step templates with the pinned Chainsaw runtime. The loader excludes
every test from execution, so its summary reports zero tests. This catches YAML
overrides that pass schema validation without creating a cluster.

For live tests, install Docker, kubectl, jq and Python 3. Run `make test-e2e` to build
the manager once and run the [kind scenarios](https://github.com/alexandrust88/openbao-config-operator/tree/main/test/kind) on a disposable cluster.
Use `make test-e2e-run` to retain the cluster and `make cleanup-test-e2e` to remove it.

The runner gets a private kubeconfig from kind, applies the three-node TLS OpenBao
manifests and installs the local chart with the image ID as its tag. Both admitted manager pods must use that image before and after leader replacement. Chainsaw runs
the suites serially because failover changes the shared cluster. Each scenario
declares the desired resources, waits for reconciliation and checks OpenBao directly.
The field suite runs twice, at root and in a child namespace. The report checker
requires every named step for each scenario, including both field runs.

CI keeps the installation for the live kit, then removes the cluster before the
quickstart. The GitOps lab separately checks controller-driven sync and drift repair.
The kind regression deliberately applies its own fixtures so a GitOps controller
cannot undo a fault injection before the operator sees it.

### Find a scenario and its results

| Scenario | Entry point | What to inspect |
| --- | --- | --- |
| Reconciliation, isolation, lifecycle, field changes and failover | `make test-e2e` | `test/kind/` and the step results in `e2e-results` |
| Live examples and documentation | `e2e` workflow | `test/livekit/chainsaw/` and `test/docs-kind/` |
| Shared applications and provider integrations | `integration lab` workflow | `test/chainsaw/`, `test/lab/` and `lab-shared-results/lab-junit.xml` |
| Argo CD and Flux | `make lab-argocd` or `make lab-flux` | `test/gitops-kind/` checks the selected Git revision and drift repair |
| Helm upgrades and release admission | Chart and release workflows | `test/helm-kind/` and `test/admission-kind/` |

The shared lab builds the operator once. Flux deploys the application fixtures from
`gitops/scenarios/`. Other profiles still use their own setup clients for dynamic
configuration. Chainsaw checks the current generation of operator resources and
calls the clients that perform logins, lease operations and cryptographic checks.
The runner removes temporary workloads between profiles and tears down the cluster
after collecting results. A failed profile remains failed even when later ones pass.

Crypto profiles can change the OpenBao topology and run on separate clusters.
Hosted Okta and Auth0 tests run only on protected main with provider credentials.
PRs validate their test definitions offline. The Go unit, envtest, API coverage
and standalone OpenBao integration suites remain independent of kind.

## Lifecycle regression coverage

Lifecycle checks run at three levels. Engine tests exercise the shared state machine with
controlled failures; integration tests exercise kind-specific API behaviour against OpenBao;
kind e2e tests exercise real Kubernetes finalizers, namespace garbage collection and the installed chart.

| Lifecycle contract | Regression coverage |
| --- | --- |
| Create, conflict, adoption and duplicate ownership | Engine and integration tests; e2e confirms an orphan remains unchanged until explicitly adopted, in root and child OpenBao namespaces |
| Orphan versus Delete | Engine and kind-specific integration tests; e2e reads remote policies after deleting their CRs in root and child namespaces |
| Destructive deletion | E2e verifies a TransitKey remains while `DeleteGuarded`, then either deletes after annotation approval or remains after switching to Orphan |
| Policy transitions | Engine tests cover Orphan to Delete and Manage to Observe to Manage, preserving ownership without extra writes |
| Paused deletion | Engine tests verify resource-, Kubernetes namespace- and server-level pauses prevent remote calls until resumed |
| Failed cleanup | Engine tests verify permission errors, outages and timeouts retain finalizers, then finish after recovery; another controller's finalizers remain untouched |
| Missing parents | E2e removes auth and secrets mounts while dependent CRs remain; child cleanup succeeds, retained configuration recovers after parent recreation, and deleted secret values do not return |
| OpenBao namespace deletion | E2e verifies nested namespaces block parent deletion, removal proceeds child-first, and contained data is lost even for Orphan children |
| Kubernetes namespace deletion | E2e verifies guarded key material and orphaned remote objects survive while eligible Delete objects are removed through a surviving cluster connection |
| Retry safety | Engine tests verify repeated reconciliation does not repeat completed remote deletion; e2e separately checks steady-state writes and failover |

These shared lifecycle checks are not a claim that every CRD has every lifecycle permutation
executed live. Some kinds only support Orphan or reset a singleton configuration; external-plugin
kinds need their backend. The inventory below records those prerequisites. Conformance teardown
is cleanup, not proof of remote deletion: it may remove stuck finalizers to dispose of its fixtures.

## Live CRD coverage

`go test -tags integration ./test/livekit -run '^TestLiveInventory$' -count=1 -v`
checks the rendered overlays that the default live run actually executes against the CRD catalogue.
An example file alone does not count. `TestLiveInventory` currently classifies all 127 CRDs:

- 69 kinds must have an executable overlay scenario without a prerequisite exception.
- Three kinds, `DatabaseConnection`, `DatabaseRole` and `DatabaseStaticRole`, need PostgreSQL, so only the kind
  e2e run (`test/livekit/kind.sh`, which starts PostgreSQL) applies their overlays.
- Three built-in kinds use dedicated integration fixtures. `RabbitMQConfig` and `RabbitMQRole` have integration
  scenarios outside the default overlays, and `RaftAutopilot` needs Raft storage. `test/livekit/coverage-exclusions.yaml` names the test functions and their
  prerequisites; the inventory check verifies that those functions exist.
- 52 external-plugin kinds require plugins and backends absent from the pinned OpenBao binary.
  Schema and payload checks cover these kinds, but do not constitute live coverage.

The `Plugin` overlays build checksum-matched external auth and secrets fixture binaries, mount them and
read their health endpoints. The kind run repeats these reads after replacing the active OpenBao pod.
These fixture binaries prove that external plugin processes run. The separate
[OpenLDAP profile](labs/ldap-pki.md) exercises six backend-specific CRDs with the LDAP plugins.
URL CRLs must be fetched from the controlled server. Paused policy scenarios assert current `Synced=False/Paused`, no `Ready` condition, and no remote
policy; their intentional non-Ready state remains visible in the report.
The kit allows three minutes per OpenBao request for RSA-8192 generation under shared-runner CPU contention.

The full `make test-livekit` run requires at least one current Ready object for every overlay-covered
kind. Managed objects also need current `Synced=True`, except in Observe mode, where drift
may legitimately produce `Synced=False`. Readiness checks reject stale conditions from an earlier generation. Restricting the overlays
is useful for diagnosis, but does not prove complete coverage. Per-object prerequisite exceptions
remain visible in the reports; they are not successful reconciliations.

The live-kit CI job retains its runtime coverage in `e2e.md.coverage.json`, alongside the
per-object summary and logs. Missing reports fail the job.

The kind workflow exercises the full-field overlays through Kubernetes authentication against the
TLS active-node Service. Its result artefacts retain test logs, JUnit results and live-kit reports.
CI rejects an empty or skipped focused e2e suite. The conformance workflow retains its matrix and
logs and rejects a skipped matrix suite. Live evidence still requires the corresponding jobs to
finish successfully; inventory, compilation and workflow linting cannot substitute for that run.

## Spec-field evidence

The field evidence ledger in `hack/coverage-evidence/spec-fields.csv` inventories every
CRD spec leaf, including plugin-gated kinds. Run its gate with:

```sh
go test ./test/coverageevidence -count=1 -v
```

It runs in the ordinary CI test job and rejects missing or stale field entries and broken
test references. Its classifications distinguish examples, readiness checks, independent
remote readback, functional behaviour and admission checks. An `unknown` entry means the
assertion has not been catalogued; it does not establish that the field is unimplemented.
The ledger links test source, not successful executions. The corresponding live job must pass.

Example presence is not a live field-coverage percentage. An adapter that omits a field
from both its write and comparison can still report Ready. Independent tests must assert
the expected OpenBao API value or demonstrate its effect, including relevant update,
omission and deletion behaviour. Arbitrary maps and external backends also require
explicitly bounded contracts; one example cannot prove every possible combination.

The kind runtime-field regression uses server-generated IDs and mount accessors in root
and child OpenBao namespaces. It checks identity aliases and memberships, OIDC assignments,
MFA enforcement, access grants and role-scoped quotas through direct OpenBao reads. The
identity integration suite additionally injects out-of-band changes and checks repair.
These checks supplement full-field overlays; neither suite proves every CRD field or all
identity-provider login flows.

External-key tests configure OpenBao's built-in Transit provider. They check encryption and
signing across provider and consumer keys, verify a PKI issuer's public key and issued
certificate, and retain provider keys after deleting consumer resources. `PKIKey` creation,
external key type and deletion are checked separately. Reuse through
`intermediate/generate/existing` is not covered, so that operation is not claimed as working.
This local provider does not establish compatibility with hardware-specific providers.

Audit collector tests assert actual HTTP and TCP request/response delivery for root and child
operations, device recovery and delivery stopping after deletion. Syslog transport remains
outside those tests.

## Diagnose slow GitHub Actions checks

Compare the workflow creation time with the first runner step and the job finish time.
The wait before that step can include dependencies, concurrency limits and runner queues.
Use a completed run ID from the Actions page.

```bash
gh run view "$run_id" --json createdAt,jobs --jq '
  .createdAt as $created | .jobs[] | select(.steps[0].startedAt != null) |
  [.name, $created, .steps[0].startedAt, .completedAt] | @tsv'
```

For example, the [December 15 conformance run](https://github.com/alexandrust88/openbao-config-operator/actions/runs/49634002059)
waited almost seven minutes before execution. The job took another 12 minutes 35 seconds,
including 203 seconds checking for unexpected writes and 476 seconds checking defaults.
In the [same revision’s CI run](https://github.com/alexandrust88/openbao-config-operator/actions/runs/49634002062),
the identity integration job started over 21 minutes after workflow creation and finished in
under five minutes. These figures describe one run and will vary with runner availability.

CI groups integration tests into four jobs to share compilation and envtest setup. The
`rest` job catches test names outside the explicit groups. Manifest validation caches tools and schemas. Linux amd64 runners
download checksum-pinned binaries for yq, Kustomize, kubeconform, kind, controller-gen,
setup-envtest and crane. The lint job also caches module downloads for tidy and
the plugin fixture. Browser jobs cache npm packages by lockfile, and Pages caches
pip downloads while requiring the hashes in the documentation requirements file. The first job to
populate the [Go module cache](../security/ci-security.md#runner-auditing-and-coverage-uploads)
saves it before compilation. Jobs that start together on a cold cache may still
download the same modules. On a new matching PR revision, the integration lab and GitOps workflows
cancel superseded runs for that PR. The integration lab shares one disposable kind cluster across its selected profiles.
Scheduled runs, manual runs and the credentialed SaaS lab keep their existing lifecycle.

## Conformance timing

The defaults phase runs eight kinds concurrently by default, starting the kinds with the most
optional fields first. `CONF_PARALLELISM` accepts 1–16 workers. CI sets `CONF_DRIFT_INTERVAL=2s`;
local runs default to four seconds. Observation windows scale with this interval while retaining
the required reconcile counts and per-field assertions. A missing reconcile or failed metrics
scrape fails the measurement rather than counting as zero writes. `AccessLevel` is an event-driven
Kubernetes template: its separate test checks current-generation readiness after setting and
removing fields, and zero OpenBao writes across the same observation windows.

The matrix includes setup, phase, per-kind and optional-field timings; a sibling `*-timings.json`
file carries the same measurements for comparisons. Use the same kinds, phase, machine and
drift interval when comparing runs. More workers overlap observation waits; they do not remove
the time required to observe successive reconciles.

## User and workload integration lab

[Run the local lab](../tutorials/local-lab.md) runs real user OIDC, user and machine JWT,
internal/external group membership, tenant-scoped ESO delivery, cert-manager PKI and an external
LDAP directory. `make lab-identity`, `make lab-authentik`, `make lab-zitadel`, `make lab-eso` and
`make lab-pki` exercise their respective profiles after `make lab-up`. The ESO profile also
checks generated-credential rotation, projection ownership/recovery and retained-value adoption.
`make lab-transit` runs application encryption, rewrap and cross-key migration with Kubernetes
workload identities in root and a child namespace, plus all 15 software-backed key algorithms,
version floors, denied access and destructive-delete guards. It does not cover external-key
providers or wait for scheduled automatic rotation.

The [RabbitMQ profile](labs/coverage-gaps.md#rabbitmq-lease-lifecycle) adds a real
broker to the configuration checks. Look for topic denials and a failed reconnect
after revocation in all three OpenBao namespaces.

The [LDAP and PKI labs](labs/ldap-pki.md) use the manifests in `examples/kind`.
On a fresh lab, `make lab-ldap` registers the LDAP auth and secrets plugins and checks
directory login, group and user mappings, leased and static accounts, and browser login
through Keycloak. The PKI profile checks all eight PKI kinds in root and two child namespaces.
The LDAP, groups and PKI profiles report spec fields on current, reconciled objects.
The groups profile checks 300 Keycloak group IDs per user and policy changes.
The ownership profile checks contention, adoption and deletion across two connections.

The `integration lab` workflow selects affected profiles on pull requests and runs all
profiles nightly. The **shared kind lab** job builds once, runs profiles sequentially
and records each result and duration. A failed profile marks the job failed even
when later profiles pass.

The [applications profile](../tutorials/local-lab.md#test-applications-with-flux) checks
Flux revision convergence and OpenBao access before running Chainsaw. Download
`lab-shared-results` for the combined log and the Chainsaw JUnit report when available.

Browser tests use the official, digest-pinned Playwright container and a localhost OIDC callback.
They verify the provider login and OpenBao authorisation result; they do not exercise the entire
OpenBao web UI.

[Run the SaaS identity lab](../guides/saas-identity-lab.md) needs provider credentials and removes the
resources it records. Self-hosted profiles need no external provider account.
All identity matrices cover root and two child namespaces with role-specific access checks;
provider guides distinguish human ID tokens from service-account access tokens. Unit fixtures
verify the harness separately and do not count as live provider evidence.
Cloud plugins requiring accounts or credentials remain outside this lab's live coverage.

## Dynamic database profiles

`make lab-database DATABASE_PROFILE=<provider>` runs the shared lifecycle against PostgreSQL,
MySQL, MariaDB, Cassandra, InfluxDB or Valkey.
[Run the database lab](labs/database-lab.md) covers the runner, each engine profile and its limits.
The lab removes each database workload namespace after its `db-*` profile.
Check the profile result for the commit under review.

| Assertion | Scope and limit |
|-----------|-----------------|
| Dynamic issuance | Two distinct users and renewable leases in root and `lab-alpha`, issued through ServiceAccount-authenticated workload tokens |
| Database access | Real reader login and fixture read; engine-specific rejection of writes and other-tenant data access |
| OpenBao tenancy | Issuance in the other namespace is rejected |
| Lease renewal/revocation | Administrator renews one lease and revokes it; a new database login is rejected, while the independent second lease remains usable |
| Cleanup | Probe Jobs, temporary credential Secrets, outstanding leases and workload token are removed; persistent lab configuration remains until cluster teardown |
| PostgreSQL-only extension | Dedicated per-tenant administrator connection with `rotateRootOnCreate`; scheduled `DatabaseStaticRole` rotation and old/new fresh-login checks |
| Not covered | Static/root rotation for other engines, natural expiry, existing-session termination, database HA and backup/restore |

PostgreSQL, MySQL, MariaDB, Cassandra, InfluxDB and Valkey use built-in database plugins.
External database plugins, including MongoDB, are outside the runnable suite. Redis alias support is
not evidence of a tested Redis server, and Elasticsearch is not tested. Unit tests
and chart rendering validate the harness and resource shape, not database interoperability.

## GitOps delivery regression

`make lab-argocd` and `make lab-flux` each create a fresh kind cluster and deploy the
checked-in `gitops/` examples. Argo CD is installed from its Helm repository with its server UI;
Flux uses Flux Operator. Both read the public GitHub repository and install published OpenBao
and operator Helm charts. Neither requires Git credentials or a private Git service.

The `GitOps regression` workflow runs these commands on changes to the deployment
examples or lab harness, weekly and on manual dispatch. Guide-only edits use
offline checks without starting either GitOps cluster. CI pins Git sources to the pull request's public head commit. The chart versions
are pinned separately: this verifies released-chart deployment, not an unpublished manager build.
The ordinary operator e2e suite continues to test the current source build.

Live requests check root and child namespace policies, AppRole permissions and transit operations.
The tests introduce Kubernetes and OpenBao drift and check that the corresponding controllers
restore the declared state. Readiness must refer to the current generation and expected source
revision. The examples are rendered and their operator resources validated against CRDs before
cluster testing.

TLS and initial credentials are generated outside Git. No test pushes commits to the public
repository, so this suite does not claim Git-update, Git-prune or promotion coverage. It also does
not test dashboard SSO. Run them with [Run the Argo CD lab](../how-to/argocd-lab.md) and
[Run the Flux lab](../how-to/flux-lab.md).

## Scoped checks

When several changes are in progress in one tree, check only your packages:

```bash
gofmt -l api/<group> internal/controller/<group>
go vet ./api/<group>/... ./internal/controller/<group>/...
go test ./internal/controller/<group>/... -count=1
make bao && BAO_BIN="$PWD/bin/bao" go test -tags integration ./test/integration/... -run '<Test>' -count=1
git status --porcelain -- api config/crd/bases
```

The last command must list only your types, deepcopy and CRD files.

Generate with controller-gen scoped to your group, as described in [AGENTS.md](../../AGENTS.md).

## Evidence rules

- Changing an OpenBao endpoint or payload: add or update an adapter unit test with a fixture
  shaped like a real read, not derived from the code under test. Cover the custom rules with
  negative cases: write-only keys are not compared, aliases map read names to write names, sets
  ignore order, durations compare in seconds.
- Changing API markers or CEL: regenerate, inspect the CRD and RBAC diff, and add an envtest case
  that a valid object is accepted and an invalid one is rejected with the expected message.
- Steady state: an integration scenario lets an unchanged object pass several drift intervals and
  asserts that no write happened, for example through `obco_writes_total{kind}` or a value a
  rewrite would reset.
- Delete behaviour: assert that `Delete` removes the object and that `Orphan` leaves it in OpenBao
  after the custom resource is gone.
- Give each external-plugin kind a golden payload test. Record live coverage separately,
  including the plugin and backend used. Track remaining gaps in the [tech-debt register](tech-debt.md).
- Live tests use a local `bao server -dev` or the disposable kind cluster. Never point them at a
  shared or production OpenBao or Kubernetes cluster.
- Bumping the pinned OpenBao release (`BAO_VERSION` in `inventory/tools.mk` and the image in
  `hack/e2e/openbao.yaml`): run `make test-integration` and record any changed wire shape in
  the affected adapter tests.

### Run one integration-lab profile

The `integration lab` workflow accepts a `profile` for manual runs. Select `db-mysql`, for
example, to diagnose that fixture without running the full suite. For pull requests, `hack/ci/lab-profiles.py`
selects profiles from changed paths. For example, a change to `hack/lab/databases/mysql.py`
selects `db-mysql`, while a change to `hack/lab/up.sh` selects every profile.

```bash
gh workflow run lab.yml --ref "$(git branch --show-current)" -f profile=db-mysql
```
