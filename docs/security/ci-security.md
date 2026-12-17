---
description: "Review CI permissions, dependency checks, build isolation and release security controls for OpenBao Config Operator."
---

# CI security

How the GitHub Actions workflows in `.github/workflows` are protected, what each security job checks, and what to do
when a change adds an action or a tool. The repository settings that back this page (rulesets, allowed actions,
environments) are in [GitHub settings](../maintainers/github-settings.md).

## Trust model

| Workflow trigger | Who can start it | Token and secrets |
|------------------|------------------|-------------------|
| `pull_request` | anyone with a fork; runs for outside contributors wait for a maintainer's approval | forks get read-only access and no secrets. CodeQL and zizmor request `security-events: write` for scanning results on same-repository PRs |
| `push` to `main` or `release-*`, `schedule`, `workflow_dispatch` | maintainers (merged pull requests) | per job, see below |
| `push` of a `v*` tag | the owner creates a protected tag and CI verifies its SSH signature | the publish jobs, which start only after a maintainer approves the `release` environment |
| `workflow_run` (`pages.yml`, `verify-release.yml`, `release-admission.yml`) | a successful tag-push run of `release` | runs the default branch, reads no artifact of the triggering run |

Rules every workflow follows:

- `permissions: {}` at the top; each job asks for the scopes it needs. Only the jobs that publish artifacts or main-branch coverage, sign or attest get
  `packages: write`, `id-token: write` or `attestations: write`, and none of them runs on a pull request.
- No `pull_request_target`, `issue_comment` or `issues` trigger. Keep release and provider secrets out of pull requests.
  Follow GitHub’s [secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use).
- Pages builds PR previews but deploys only from protected `main`. For a
  [workflow_run](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)
  rebuild it also checks the release repository, event, result and tag prefix.
- Every `actions/checkout` sets `persist-credentials: false`.
- Values a contributor controls (pull request title, branch, tag, inputs) reach shell scripts only through `env:`,
  never as `${{ }}` inside `run:`.
- Every action is pinned to a full commit SHA with a `# vX.Y.Z` comment; every container image is pinned by digest;
  every binary the Makefile or a workflow downloads itself has its version and SHA-256 recorded in the repository
  (bao, actionlint and ocm per OS and architecture in `inventory/tools.mk`, Helm scanners in
  `inventory/quality.pins`, and pinact and poutine in the workflow `env:`), or is built with `go install` at an exact version (the
  Go checksum database verifies it). The envtest control-plane binaries are fetched by `setup-envtest`, which checks
  them against its release index, and cosign by the SHA-pinned `sigstore/cosign-installer` action.
- Cosign signing is keyless (OIDC to Sigstore), so the repository holds no cosign key. Release automation reads three environment
  secrets, including the release-please GitHub App key (`RELEASE_APP_PRIVATE_KEY`, `release-please`
  environment), and the GPG chart signing key and its passphrase (`HELM_SIGNING_KEY`, `HELM_SIGNING_PASSPHRASE`,
  `release` environment), which only the step that packages the chart reads
  ([chart signing key](../maintainers/release-process.md#chart-signing-key)).
- The optional [SBOM export](../maintainers/sbom-export.md) reads credentials only for the selected destination on protected `main`.
- GitHub-hosted runners only. No AI agent runs in CI.

## Checks on published releases

| Workflow | When it runs | What it checks |
| --- | --- | --- |
| `verify-release` | After publication, daily, manually and on changes to verification code | [Release evidence](hardening.md), Conforma signature policy, OpenVEX statements, SBOMQS scores and current Trivy and Grype findings on both platforms |
| `release-admission` | After publication, weekly, manually and on related pull requests | [Kyverno and Sigstore Policy Controller](release-admission.md) in separate kind clusters |
| `dependency-track` and `guac` | Weekly, manually and on related pull requests | [SBOM ingestion and readback](../maintainers/sbom-export.md) on isolated servers |

Post-publication failures require investigation. They cannot roll back a release.
Pull requests cannot select an export destination or access the export environment.

## Runner auditing and coverage uploads

The shared Go setup caches modules by operating system, architecture, Go version and
the root module files. Jobs run `go mod download` and `go mod verify` and reject
changes to `go.mod` or `go.sum` before saving the cache. Compiler output is separate
for race tests, integration tests and manager builds. Pull requests restore compiled
packages without uploading a separate build cache for every PR. CodeQL restores modules only
so that it observes compilation. The executable cache requires an exact match on
the tool set, Go version and build recipes.
Release image builds and provenance signers do not use that cache. Label previews have
read-only access on pull requests. Only a protected main-branch run can update labels.
Release Please uses a scoped GitHub App token and receives no separate repository token
permissions.

StepSecurity Harden-Runner runs first in the public repository’s lint, Go test, integration shard,
kind e2e, crypto lab and Renovate validation jobs. Audit mode sends runner activity metadata,
including network destinations, to StepSecurity. It does not block connections. Do not put
credentials in command arguments. Release signing and live SaaS jobs do not run the agent.

The test job publishes `cover.out` as a GitHub artifact. Two separate jobs download the report
from that run. The PR job uses a public, owner-prefixed branch name and has read-only permissions.
Only the job for pushes to `main` can request a [Codecov OIDC token](https://github.com/codecov/codecov-action#using-oidc).
The reusable CI caller permits OIDC, but the coverage upload jobs skip release tags and manual
release runs. Neither upload job executes the tests. The action verifies the pinned CLI by
signature, disables report discovery and uploads only the specified report. The 80% changed-line
target is informational. It measures Go statements separately from CRD field and live API coverage.

Live SaaS jobs disable Go caching, verify modules and install locked browser dependencies
with npm lifecycle scripts disabled before loading the provider credential.

## Diagnostic artifacts

Live-kit uploads the Markdown report and coverage JSON. Conformance uploads the selection
and, when the suite runs, the matrix. Both keep the temporary envtest kubeconfig outside
report directories. The kind job uploads selected test logs and reports. Its failure
diagnostics show pod status and event reasons without dumping container logs or resource specs.

When investigating a failure, share the smallest relevant excerpt. Check older artifacts
for unintended files before sharing them, especially archives from directory-wide uploads.

## Security jobs

| Job (workflow) | Checks | Blocks the merge |
|----------------|--------|------------------|
| `actionlint` (`workflows.yml`) | workflow syntax, expressions and shellcheck on `run:`; shellcheck on `hack/chart/*.sh`, `hack/e2e/release-admission.sh`, `hack/release/*.sh`, `hack/github/*.sh`, `hack/docs/*.sh`, `hack/ci/*.sh`, `hack/e2e/postgres.sh` and `test/livekit/kind.sh` | yes |
| `zizmor` (`workflows.yml`) | template injection, token permissions, dangerous triggers, cache poisoning, unpinned actions; uploads the full audit to code scanning | yes, on medium or higher |
| `pinact` (`workflows.yml`) | every `uses:` is a full SHA, its version comment resolves to that SHA upstream (no impostor commits from forks), and the release is at least 7 days old | yes |
| `poutine` (`workflows.yml`) | untrusted checkout plus execution, injection, known-vulnerable actions, self-hosted runners on pull requests | yes |
| `analyze (go)`, `analyze (actions)` (`codeql.yml`) | CodeQL for the Go code and for the workflows | yes, high alerts |
| `gitleaks` (`secret-scan.yml`) | PR commits under the base branch policy, branch pushes, release history and a daily history scan | yes |
| `osv-scanner` (`osv.yml`), `govulncheck` (`ci.yml`) | known vulnerabilities in dependencies | yes |
| `dependency-review` (`dependency-review.yml`) | new dependencies with high-severity advisories or a denied licence | yes |
| `scorecard` (`scorecard.yml`) | OpenSSF Scorecard of the repository settings and workflows | via the code scanning rule on this repository |

Accepted findings are suppressed one by one with a reason: `.github/zizmor.yml` or a `# zizmor: ignore[...]` comment on
the line, and `.github/poutine.yml`. Both files are owned by the maintainers (`.github/CODEOWNERS`).

## Helm security checks

The required `manifests` job runs Helm lint, chart unit tests and kubeconform.
It renders the default cluster-wide manager and a plugin-enabled manager limited to
`team-a`. KubeLinter and Trivy inspect both profiles. The checks reject host access,
privilege escalation, writable root filesystems, missing network policy, wildcard RBAC
and changes to the expected Secret permissions.

| Finding | How CI handles it |
| --- | --- |
| KubeLinter requests pod anti-affinity | CI checks hostname topology spread with a selector matching the manager pods. This is a soft scheduling preference. |
| Trivy reports cluster-wide Secret access (`KSV-0041`) | Only the default manager role can receive the exception. CI checks the resource, verbs and scope separately. The scoped profile must have no cluster-wide Secret grant. |
| Checkov flags the manager API token, image pull policy, digest and CPU limit | The controller needs an API token. The source chart defaults to `IfNotPresent`, leaves CPU uncapped and acquires its digest during release packaging. Only those four checks on the manager Deployment are accepted. |

Trivy blocks other high and critical findings. Checkov runs on chart-related changes
in [the Helm workflow](../../.github/workflows/helm.yml). The kind lifecycle job first
checks that [restricted Pod Security](https://kubernetes.io/docs/concepts/security/pod-security-standards/)
rejects a root Pod. It then installs, upgrades and rolls back the operator under the same
policy. The e2e suite inspects both admitted manager replicas and asks the Kubernetes API
server which actions the manager ServiceAccount can perform. These checks cover the
chart defaults. Review additional privileges granted by other bindings in your own cluster.

To repeat the static checks with Helm, helm-unittest, yq v4, jq, KubeLinter, Trivy and
Checkov installed, run the following from the repository root.

```sh
make helm-lint helm-unittest yq
HELM=bin/helm YQ=bin/yq hack/chart/security.sh
hack/chart/checkov.sh
```

## How CI selects charts and images

The lab downloads Argo CD, Authentik, External Secrets, cert-manager and trust-manager
with [Helm pull](https://helm.sh/docs/helm/helm_pull/). It checks the archive against
[`charts.sha256`](../../hack/lab/charts.sha256) and installs that same local file.
A missing, duplicated or mismatched checksum stops installation. For a Renovate chart
update, compare the new archive SHA-256 with the publisher’s release metadata and
replace the matching filename and checksum together. Never regenerate the pins during CI.

The [LDAP lab image builder](../../hack/lab/plugins/build-image.sh) verifies each
plugin archive against [the pinned checksums](../../hack/lab/plugins/plugins.sha256)
before extraction. It selects the archive for the kind node architecture. The
`Plugin` resources use SHA-256 digests of the extracted executables. When updating
a plugin, verify the release archives for both supported architectures.

The upgrade and rollback test uses the operator chart digest in the
[Flux source](../../gitops/flux/operator/source.yaml). If the registry is unavailable,
the test fails. The Argo CD examples and the Flux OpenBao release still select exact
chart versions from public Helm repositories. Those controllers fetch their own copies
outside the lab installer’s checksum check.

The kind jobs load the locally built manager using its full Docker image ID as the tag
and set `imagePullPolicy: Never`. Published charts select the manager by registry
manifest digest. A local Docker image ID cannot substitute for that digest.

## Helm compatibility checks

The required `manifests` job renders the chart for each Kubernetes minor from 1.31
through 1.37. It checks the default install, a two-namespace install with plugins and
monitoring enabled, and the Kustomize installer. [Kubeconform](https://github.com/yannh/kubeconform)
uses pinned Kubernetes and monitoring schemas in strict mode. A missing schema fails
the job. The only exception is `apiextensions.k8s.io/v1/CustomResourceDefinition`.
The Helm lifecycle job sends every rendered CRD, including plugin types, to the kind
API server with strict validation and server-side dry run.

[Pluto](https://pluto.docs.fairwinds.com/advanced/) checks the 1.37 renders for known
deprecated and removed APIs. CI first tests the scanner against the old
`policy/v1beta1` PodDisruptionBudget at two Kubernetes versions. A clean result covers
the APIs in Pluto's catalog. Check the target cluster before upgrading.

The [Helm workflow](../../.github/workflows/helm.yml) runs on relevant changes,
on Mondays and on manual dispatch. The compatibility job checks three things.

- The stable and prerelease packages have the expected versions and image metadata.
  The stable archive contains the values schema and its Artifact Hub catalogue and
  examples match the rendered kinds.
- Existing CRDs retain their served versions, fields and allowed values. Pull requests
  compare against the base commit and pushes against the previous commit. Weekly and
  manual runs resolve the latest immutable release to a commit SHA before checkout. The check flags changed
  CEL constraints for review even if two expressions are equivalent.
- [Promtool](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)
  parses the rendered alert rules. Checking that each alert fires still needs metrics.

To reproduce the static checks with Pluto on your path, run

```sh
make helm yq
PLUTO=pluto make validate-manifests
hack/chart/package-check.sh
python3 hack/chart/crd-compat.py --self-test
```

## Respond to a secret alert

GitHub push protection can reject supported credentials before a push lands. Actions runs
after the push. The required `gitleaks` check blocks PR merges. The separate `gitleaks-audit`
check scans branch pushes and gates release publishing, including commits reachable from
the tag. A scanner failure also blocks the release. A failed daily `secret-history.yml`
run opens or updates the scheduled failure issue.

Enable [failed workflow notifications](https://docs.github.com/en/subscriptions-and-notifications/how-tos/managing-github-actions-notifications)
and review **Security → Secret scanning** for GitHub's own alerts. Gitleaks reports a
failed check with a generic annotation. It never uploads the matches.

1. For **Possible credential leak**, treat a pushed credential as exposed. Revoke or rotate
   it at the provider immediately and review its use. Removing the line in a later commit
   leaves it in history.
2. To locate the match privately, fetch the affected branch and run
   `gitleaks git . --redact --verbose --ignore-gitleaks-allow --gitleaks-ignore-path=/dev/null --log-opts="--full-history -m HEAD"`
   with the CI version and trusted base configuration. Keep the output out of public issues.
3. For **Secret scan incomplete**, fix the scanner or checkout failure and rerun the job.
   A missing result gives no assurance that the commits are clean.

PR scans use the base branch's `.gitleaks.toml` and ignore inline exclusions and
`.gitleaksignore`. Review any necessary exception separately and scope it to a specific
test fixture, rule and value.

## Adding an action or a tool

1. Prefer a `run:` step with `gh`, `curl` or a tool the runner already has over a new third-party action.
2. Pick a release that is at least 7 days old and pin the full commit SHA with the exact version as a comment. Resolve
   the SHA from the tag yourself (`git ls-remote https://github.com/<owner>/<repo> refs/tags/<version>`) or run
   `pinact run` locally, which reads `.github/pinact.yaml`.
3. Read the action's `action.yml` at that commit: nested `uses:` must be SHA-pinned too, and inputs that pick a tool
   version must not default to `latest` (set them, as the workflows do for `cosign-release`).
4. Give the job only the permissions the action documents, and keep secrets in the step that needs them.
5. Add a third-party action to the allowed-actions list in `hack/github/apply-settings.sh` and
   [GitHub settings](../maintainers/github-settings.md), including any action it calls.
6. For a binary, record the version and SHA-256 in the step's `env:` with a `# renovate:` comment, like the pinact and
   poutine installs in `workflows.yml`; for an image, pin `tag@sha256:digest`. Renovate then proposes updates after
   the same 7-day wait.
7. If you add, rename or remove a job that should block merges, update the required-check list in both
   `hack/github/apply-settings.sh` and [GitHub settings](../maintainers/github-settings.md).

## Not adopted

- **Workflow lockfiles** (`.github/workflows/actions.lock`): a GitHub Enterprise Cloud feature, not available to this
  repository. They also do not cover reusable workflows or images; SHA pins plus the `pinact` check do.
- **harden-runner egress blocking**: a block list can only be written from an audit run of each job, and the agent
  is downloaded at run time and reports to a third party. Adding it to the signing jobs would add code with access to
  the OIDC token. The release jobs instead pull only digest-pinned images and checksum-verified tools, hold no
  long-lived secret except the GPG chart signing key in the chart job, and wait for a maintainer's approval in the
  `release` environment.
