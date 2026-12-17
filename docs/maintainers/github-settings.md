---
description: "Repository settings for OpenBao Config Operator maintainers, including required checks, Actions permissions and release protection."
---

# GitHub repository settings

The security workflows in `.github/workflows` only protect `main` if the repository settings below are in place.
Apply them once when the repository is created, and again after a workflow job is added, renamed or removed (the
required-check list must match the job names). The workflows themselves and their trust model are described in
[CI security](../security/ci-security.md).

`hack/github/apply-settings.sh` applies everything that has an API. Run it as a repository admin:

```bash
gh auth login --scopes repo,read:user
hack/github/apply-settings.sh alexandrust88/openbao-config-operator
```

It is idempotent: it updates the rulesets and environments it finds by name and creates the missing ones. The
steps it cannot do are marked "manual" below.

## Solo and strict mode

The project starts with one maintainer ([GOVERNANCE.md](../../GOVERNANCE.md#single-maintainer-phase)). GitHub never
lets the author of a pull request approve it, so a rule that requires an approval would block every change of a sole
maintainer. The script therefore has two modes:

| | solo (`SOLO_MAINTAINER=true`, the default) | strict (`SOLO_MAINTAINER=false`) |
|-|-|-|
| required approvals on `main` and `release-X.Y` | 0 | 1 |
| review from code owners | off | on |
| approval of the most recent push | off | on |
| `release` environment | manual approval by the owner; the maintainer who started the run may approve it | manual approval by the owner; prevent self-review on (see the [residual risk](release-process.md#residual-risk-the-release-gate-lives-in-the-tagged-workflow)) |

Everything else is the same in both modes: pull requests, required status checks, code scanning, linear history,
no force pushes or deletions, the tag ruleset, and the rest of this page.

Switch to strict mode in the pull request that adds the second maintainer to [MAINTAINERS.md](../../MAINTAINERS.md):
add them as collaborators and code owners, merge, then run

```bash
SOLO_MAINTAINER=false hack/github/apply-settings.sh alexandrust88/openbao-config-operator
```

and update the decision rules in [GOVERNANCE.md](../../GOVERNANCE.md#decision-making) in the same pull request.

## Prerequisites

- A repository owned by a personal account, which has no teams. The owner is the code owner in
  `.github/CODEOWNERS` and the reviewer of the `release` environment (`RELEASE_REVIEWER` names another user). The
  bypass actor of the `release-tags` and `release-branches` rulesets is the admin repository role, which on a
  personal repository only the owner holds.
- The Renovate GitHub App installed on the repository (manual, <https://github.com/apps/renovate>).
- Optional, for release pull requests (manual, not configured yet): a GitHub App owned by the repository owner, with
  the repository permissions Contents and Pull requests set to read and write, installed on this repository. Store
  its client ID as the variable `RELEASE_APP_CLIENT_ID` and a private key as the secret `RELEASE_APP_PRIVATE_KEY` of
  the `release-please` environment. Without the app, `release-please.yml` logs "release-please skipped" and releases
  are tagged by hand ([release process](release-process.md#cutting-a-release)).

## Free integrations for the public repository

Grant each GitHub App access only to `openbao-config-operator`. The external reports are
advisory. The existing Go coverage floor, dependency review and security checks remain required.

| Service | Setup | Verify |
| --- | --- | --- |
| [Socket](https://socket.dev/integrations/go) | Install the free GitHub App. It scans repository dependencies without a second CLI scan. | Look for **Project Report** and **Pull Request Alerts** on a PR. |
| [StepSecurity Community](https://github.com/step-security/harden-runner) | The first step of selected jobs audits activity on GitHub-hosted runners. | Open the insights link in **Audit runner activity** and review unexpected destinations. |
| [Codecov](https://docs.codecov.com/docs/quick-start) | Install the GitHub App. CI sends the Go coverage report automatically for public repositories. | Check the first successful upload on `main` for the baseline, then check patch coverage on the next PR. |
| [SonarQube Cloud](https://docs.sonarsource.com/sonarqube-cloud/getting-started/github) | Import this repository as a public project on a free plan. Enable **Administration → Analysis Method → Automatic Analysis**. | Check the project’s first analysis and the next PR targeting `main`. |

Sonar reads `.sonarcloud.properties` from the default branch. The file excludes generated
Go deep-copy methods. Automatic analysis needs no scanner token and does not import the Go
coverage report. Codecov handles that report. Leave paid add-ons and automatic fixes disabled.
If a service reaches a free quota, review its status before treating a missing check as a pass.

### Snyk

For pull request checks, connect GitHub in [Snyk](https://app.snyk.io/), import only this
repository and enable Open Source pull request checks. Confirm the check appears on a
dependency change. Leave automatic fix PRs off so Renovate and Dependabot own updates.

The optional `snyk.yml` workflow runs separately on demand to conserve the
[free plan](https://snyk.io/plans/) allowance. Restrict the `snyk` environment to the
`main` branch before adding a [CLI token](https://docs.snyk.io/developer-tools/snyk-cli/authenticate-to-use-the-cli).
From the repository checkout, enter the token at the hidden prompt. Once the workflow is on
protected `main`, dispatch it with the second command.

```sh
gh secret set SNYK_TOKEN --env snyk
gh workflow run snyk.yml --ref main
```

Check **Actions → snyk** for both Go modules, the Helm-rendered manager Deployment and
the locally built operator image. High or critical findings and scanner errors fail the run.
The workflow publishes no image and does not run on pull requests.

## Dependency updates

| Updates | Owner | Review policy |
| --- | --- | --- |
| GitHub Actions references in workflows and composite actions | Renovate | Group minor, patch and digest updates after a seven-day cooldown. Review major releases separately. |
| Go modules, npm, Python, images, charts and pinned tools | Renovate | Group related updates, including Kubernetes libraries and the Playwright package and browser image. |
| GitHub security advisories | Dependabot | Security PRs can open independently of the version schedule. |
| OSV findings | Renovate | Review fixes together by package manager. Go toolchain and module fixes can then pass the same scan. |

Renovate checks `uses:` references in workflows and local composite actions. It also tracks
annotated image digests, tool versions and checksums, including the Codecov CLI version.
`prHourlyLimit: 0` removes the hourly PR creation limit. `prConcurrentLimit: 10` keeps up to
ten routine PRs open so the integration suites can finish. Merge or close one to free a slot.
These limits are independent of GitHub API quotas. The hosted app manages its own credentials.

Dependabot reads `.github/dependabot.yml` from the default branch. Each ecosystem sets
`open-pull-requests-limit: 0` so Dependabot can open security fixes without duplicating
Renovate version PRs. If both bots propose a fix for the same advisory, compare the affected
manifests and merge the complete fix once. Neither bot merges changes automatically.

Keep the dependency graph, Dependabot alerts and Dependabot security updates enabled in repository
settings. Security updates do not wait for the weekly version-check schedule. Check Dependabot's
update logs and alerts after the configuration reaches the default branch. With no eligible alert,
no security PR is expected; that alone does not indicate a broken bot.

For relevant changes, `ci.yml` runs offline provider tests in `lint` and the local browser harness in `saas-browser-harness`.
For live regression, restrict the `auth0-lab` and `okta-lab` environments to the `main` branch
and store each provider's `SAAS_CREDENTIALS_JSON` only in its environment. This deployment
restriction protects the credentials even if a pull request changes the workflow.
Dispatch `saas-lab.yml` on protected `main` or set the repository variable
`SAAS_REGRESSION_ENABLED=true` to enable the weekly run.

The seven-day `pinact` action-age gate also applies
to security-update PRs; urgent action fixes may require a separately reviewed policy exception.

Install the [Renovate App](https://github.com/apps/renovate) with access to this repository.
The scheduled and manual runs of `vulnerabilities.yml` warn if the bot has no open Dependency
Dashboard. The `lifecycle/frozen` label keeps the stale workflow from closing the dashboard.
A dashboard can outlive an installation. Confirm a recent run in the App logs and
check an update PR for the expected version and checksum changes. The
`renovate-config` job in `workflows.yml` validates the repository configuration with a digest-pinned
Renovate container, a read-only checkout and networking disabled. It extracts dependencies
offline and checks both Go modules, workflow and composite actions, the Codecov CLI,
the Renovate image, BuildKit and Trivy. Use `make inventory` to locate shared pins and
variable definitions. The [repository inventory](https://github.com/alexandrust88/openbao-config-operator/tree/main/inventory)
explains which source to edit and how to rotate a release fixture. The offline job cannot query GitHub for new versions.
Only the installed App opens Renovate PRs. Review checksum pins and generated files in each
update and run the normal PR checks before merging. Renovate version updates are disabled for Helm
archives in `inventory/tools.mk` and kind, kubebuilder and kubectl in `.devcontainer/post-install.sh`,
because their managers cannot update the accompanying platform checksum pins. Update each
version and all its platform checksums together from the upstream release, then verify downloads
on the supported platforms. The normal PR checks do not exercise the devcontainer installation.
The crypto lab source archives (BouncyHsm, SoftHSM, kms-pkcs11 and nethsm-pkcs11) are also
maintained manually: update each version and archive checksum in `hack/lab/hsm/dockerfile` and
`hack/lab/nethsm/dockerfile` together; the plugin hash is computed from the built image. The NetHSM Dockerfile base is supplied by the CI build, so its
placeholder image is excluded from registry lookups. The cert-manager and trust-manager groups
of the PKI lab wait until the chart and every digest-pinned image of that group are eligible; a
partial set of pending updates does not open a PR, and `hack/lab/pki-up.sh` refuses an image tag
that differs from its chart version.

## General

Settings > General.

| Setting | Value | Why |
|---------|-------|-----|
| Allow merge commits | off | |
| Allow squash merging | on, default message "Pull request title and description" | release-please builds the changelog from the squashed title and reads footers (`BREAKING CHANGE:`, `Release-As:`) from the body, which is the pull request description |
| Allow rebase merging | off | |
| Always suggest updating pull request branches | on | the main ruleset requires up-to-date branches |
| Allow auto-merge | off | Renovate does not automerge; every update gets a human review |
| Automatically delete head branches | on | |
| Discussions | on | categories Announcements, Q&A, Ideas, Show and tell (manual) |
| Wiki | off | the docs live in `docs/` |
| Releases: enable release immutability | on | a published release's assets and tag cannot change; `gh release create` in `release.yml` uploads every asset before it publishes |

## Rulesets

Settings > Rules > Rulesets. Rulesets, not classic branch protection: they cover tags too, and Scorecard reads them.

### `main` (branch ruleset)

Target: the default branch and `refs/heads/release-[0-9]*` (the `release-X.Y` backport branches; the pattern leaves
out the `release-please--branches--*` branches release-please creates and force-pushes). Enforcement: active. Bypass
list: empty.

| Rule | Value |
|------|-------|
| Restrict deletions | on |
| Block force pushes | on |
| Require linear history | on |
| Require a pull request before merging | solo mode: 0 approvals; strict mode: 1 approval, require review from code owners, require approval of the most recent push. Both: dismiss stale approvals on push, require conversation resolution, allowed merge method: squash |
| Require status checks to pass | require branches to be up to date; the checks below, source "GitHub Actions" |
| Require code scanning results | CodeQL with security alerts "High or higher" and alerts "Errors". The script preserves additional scanners and their thresholds on reapply, including Scorecard and zizmor here |
| Require signed commits | optional (`REQUIRE_SIGNED_COMMITS=true` in the script). Squash merges made in the GitHub UI are signed by GitHub, so this only constrains direct pushes to release branches |

The settings script defines the following individual checks. The live ruleset can differ.
On 16 December 2026 the `main` ruleset required 22 of these checks, excluding
`docs-examples`, `saas-browser-harness` and `renovate-config`. Compare the live list before applying settings.

| Workflow | Check |
|----------|-------|
| `ci.yml` | `lint`, `test`, `integration`, `namespaces`, `livekit`, `verify-generated`, `api-coverage`, `govulncheck`, `manifests`, `docs-examples`, `saas-browser-harness` |
| `e2e.yml` | `e2e` |
| `conformance.yml` | `conformance` (runs on every pull request and measures only the kinds it touches, every kind of a group whose Go code changes, every kind when shared code changes, or reports "no kinds affected") |
| `codeql.yml` | `analyze (go)`, `analyze (actions)` |
| `dependency-review.yml` | `dependency-review` |
| `secret-scan.yml` | `gitleaks` |
| `osv.yml` | `osv-scanner` |
| `workflows.yml` | `actionlint`, `zizmor`, `pinact`, `poutine`, `renovate-config` |
| `pr-title.yml` | `Conventional commit title` |
| `pages.yml` | `pages` (runs on every pull request and builds the site only when a docs path changed) |

The required `manifests` job runs Helm unit tests, KubeLinter, Trivy and the
[rendered chart checks](../security/ci-security.md#helm-security-checks).
Keep `labels` and the path-filtered `helm.yml` jobs out of the required list.
Checkov and the kind install, upgrade, rollback and uninstall tests run on chart-related
changes. A required workflow skipped by a path filter can block unrelated merges.

### Migrate required checks in stages

The settings script defaults to `CHECK_MODE=legacy`, the 25 individual checks listed
above. The proposed migration replaces 16 of those checks with eight gates. The other
nine remain required in every mode. They are `e2e`, `conformance`, both CodeQL analyses,
`dependency-review`, `gitleaks`, `osv-scanner`, `Conventional commit title` and `pages`.
The separate code scanning rule stays active.

| Gate | Jobs it checks |
| --- | --- |
| `gate / policy` | CI scope selection and its tests |
| `gate / quality` | `lint`, `verify-generated`, `api-coverage` |
| `gate / tests` | `test`, `integration` |
| `gate / regression` | `namespaces`, `livekit`, `saas-browser-harness` |
| `gate / helm` | `manifests` |
| `gate / docs` | `docs-examples` |
| `gate / security` | `govulncheck` |
| `gate / workflows` | `actionlint`, `zizmor`, `pinact`, `poutine`, `renovate-config` |

Each gate checks the results of its own workflow dependencies. Scope selection must
succeed. A selected job must succeed, and the integration aggregate must always succeed.
An unselected job can be skipped. Missing dependencies, failures and cancellations
fail the gate.

Preview each list offline. This command makes no API calls.

```bash
for mode in legacy both gates; do
  echo "$mode"
  CHECK_MODE=$mode hack/github/apply-settings.sh --print-checks
done
```

1. Merge the workflows under the current rules. On new pull requests for docs, Go,
   charts and workflows, verify all eight gate names and the jobs selected for each change.
   Confirm that a failing selected job fails its gate. Update open branches that predate
   the gates before requiring them.
2. Compare the preview with the live ruleset. Preserve any extra protections before
   proceeding. The settings script replaces the ruleset and reapplies repository settings.
   Keep the same maintainer, reviewer and signature options throughout.
3. Run the settings script with `CHECK_MODE=both` and the repository argument to require
   both sets of checks. Test the same changes under this ruleset before switching.
4. Only after validation, run it with `CHECK_MODE=gates` to require the eight gates
   alongside the nine independent checks. Keep this option on future settings runs.
   Reapply `CHECK_MODE=legacy` to restore the individual checks.

### `release-branches` (branch ruleset)

Target: `refs/heads/release-[0-9]*`. Enforcement: active. Bypass list: the admin repository role, on a personal repository only the owner (always).

| Rule | Value |
|------|-------|
| Restrict creations | on: only maintainers create a backport branch. A new `release-X.Y` branch can deploy to the `release-please` environment, which holds the GitHub App key, so a writer who could create one with an unreviewed workflow could read that key |

### `release-tags` (tag ruleset)

Target: `refs/tags/v*`. Enforcement: active. Bypass list: the admin repository role, on a personal repository only the owner (always).

| Rule | Value |
|------|-------|
| Restrict creations | on: only the bypass list can push a `v*` tag, and that push starts the release |
| Restrict updates | on: a published tag never moves |
| Restrict deletions | on |

### `release-tags-signed` (tag ruleset, optional)

Created only with `REQUIRE_SIGNED_COMMITS=true` (and deleted again without it). Target: `refs/tags/v*`. Enforcement:
active. Bypass list: empty, because a bypass actor skips every rule of its ruleset, so a signature rule inside
`release-tags` would never apply to the maintainers who push the tags.

| Rule | Value |
|------|-------|
| Require signed commits | on: the commit a `v*` tag points at must carry a signature GitHub verifies |

The release workflow separately requires an SSH signature on the annotated tag object.
Configure the approved public key in the repository variable `RELEASE_SSH_PUBLIC_KEY`
before pushing a tag. Follow [release tag signing](release-process.md#release-tag-signing)
even when the optional signed-commit ruleset is disabled.

## Security

Settings > Advanced Security (called "Code security" on older plans).

| Setting | Value | Why |
|---------|-------|-----|
| Private vulnerability reporting | on | the intake channel in `SECURITY.md` |
| Dependency graph | on | needed by Dependabot alerts and `dependency-review` |
| Dependabot alerts | on | supplies advisory-driven security updates |
| Dependabot security updates | on | Dependabot handles GitHub advisories and Renovate checks OSV |
| Dependabot version updates | disabled for all ecosystems | Renovate handles routine updates, including GitHub Actions |
| Secret scanning | on | |
| Push protection | on | blocks a push that contains a known secret format; `secret-scan.yml` covers the history |
| Code scanning default setup | off | `codeql.yml` is the advanced setup; default setup and a CodeQL workflow cannot both run |

Code scanning receives SARIF from three workflows: CodeQL (`codeql.yml`), zizmor (`workflows.yml`) and Scorecard
(`scorecard.yml`).

## Actions

Settings > Actions > General.

| Setting | Value | Why |
|---------|-------|-----|
| Actions permissions | allow the organization's and select non-organization actions | |
| Allow actions created by GitHub | on | `actions/*`, `github/codeql-action/*` |
| Allow actions by verified creators | off | only the explicit list below |
| Allowed actions and reusable workflows | see list | every third-party action in the workflows, including nested ones |
| Require actions to be pinned to a full-length commit SHA | on | every `uses:` is SHA-pinned; Renovate updates the action pins |
| Fork pull request workflows from outside collaborators | require approval for all external contributors | |
| Workflow permissions | read repository contents and packages | each job asks for what it needs; workflows start from `permissions: {}` |
| Allow GitHub Actions to create and approve pull requests | off | release-please uses a GitHub App token, see [release-process.md](release-process.md) |
| `pull_request_target` event policy | leave it blocked (the public-repository default from 2026-12-02) | no workflow uses `pull_request_target`; allowing it would only open a path for one added later |
| Require workflow lockfiles | not available | an Enterprise Cloud feature; the SHA pins plus the `pinact` check cover the same ground, see [CI security](../security/ci-security.md) |

Allowed third-party actions (update when a workflow adds one):

```text
crazy-max/ghaction-github-labeler@*
codecov/codecov-action@*
docker/login-action@*
docker/setup-buildx-action@*
googleapis/release-please-action@*
ossf/scorecard-action@*
sigstore/cosign-installer@*
step-security/harden-runner@*
```

## Environments

Settings > Environments.

| Environment | Deployment branches and tags | Protection |
|-------------|------------------------------|------------|
| `release` | tags `v*` only | required reviewers: the owner (`RELEASE_REVIEWER`); prevent self-review off in solo mode, on in strict mode (see [solo and strict mode](#solo-and-strict-mode)); holds the secrets `HELM_SIGNING_KEY` and `HELM_SIGNING_PASSPHRASE`, set by hand ([chart signing key](release-process.md#chart-signing-key)); cosign signing is keyless. Every publishing job of `release.yml` (`image`, `chart`, `ocm`, `assets`) uses it, so each waits for its own approval |
| `release-please` | branches `main` and `release-[0-9]*` | none; holds `RELEASE_APP_CLIENT_ID` (variable) and `RELEASE_APP_PRIVATE_KEY` (secret), set by hand; new `release-*` branches are restricted by the `release-branches` ruleset |
| `github-pages` | branch `main` only (the script creates it if the first Pages deployment has not) | none |

## Pages

Settings > Pages: source "GitHub Actions". The site is built and deployed by `pages.yml`.

## Private repository

The workflows also run while the repository is private on a free plan. The features that need a public repository
(or GitHub Advanced Security) are skipped, and they switch on by themselves once the repository is public:

| Workflow | Skipped while private | Still runs |
|----------|-----------------------|------------|
| `codeql.yml` | the CodeQL analysis and upload; `analyze (go)` and `analyze (actions)` pass without analysing | |
| `dependency-review.yml` | the whole job; the `dependency-review` check passes as skipped | `osv-scanner` (`osv.yml`) covers known vulnerabilities |
| `workflows.yml` | the zizmor SARIF report and its upload | the zizmor gate (`--min-severity=medium`), `actionlint`, `pinact`, `poutine` |
| `scorecard.yml` | the Scorecard run, its publication and upload | |
| `pages.yml` | `configure-pages`, the Pages artifact and the `deploy` job | the docs and Helm index build, so the `pages` check still fails on a broken site |

`codeql.yml` and `scorecard.yml` read the visibility from the API because schedule events carry no repository
object; the others use `github.event.repository.private`. `gitleaks`, `osv-scanner`, `govulncheck` and the tests do not
depend on the visibility.

The repository settings have the same limit. On a private repository of the free plan,
`hack/github/apply-settings.sh` prints one warning for each setting it skips and applies the rest: the general
settings, Dependabot alerts and security updates, the Actions policy (allowed actions, SHA pinning, read-only default
token, fork pull request approval) and immutable releases. It skips deployment environments on this plan.
Keep publishing disabled until you can enforce the rules below.

On supported plans the script stops if GitHub rejects environment protection or if it finds extra deployment
refs. Review the existing policies before retrying. Earlier API updates remain in effect.

The following protections are unavailable on the private free plan.

| Setting | While it is missing |
|---------|---------------------|
| rulesets `main`, `release-branches`, `release-tags` (and `release-tags-signed`) | no required pull request, status checks, code scanning results or linear history, and no force-push block, on `main` and `release-X.Y`; anyone with write access can create, move or delete a `v*` tag and start the release |
| `release` environment: required reviewer, deployment tags `v*` | no independent approval gate. The release workflow rejects unprotected tag pushes |
| `release-please` and `github-pages` environments: deployment branches | no environment-level branch restrictions. The workflows require protected refs |
| secret scanning and push protection | `secret-scan.yml` (gitleaks) is the only secret check |
| private vulnerability reporting | the intake channel in `SECURITY.md` is closed |
| Pages source | `pages.yml` skips deployment |

When the repository becomes public (or moves to a paid plan):

1. Run `hack/github/apply-settings.sh` again: it applies everything it skipped and the rest of this page. A setting
   it still warns about is not available on that plan.
2. Make the `ghcr.io` packages public (Package settings > Change visibility), see
   [release-process.md](release-process.md).
3. Run `scorecard.yml` once (`push` to `main` or wait for the schedule) and check that the results appear in
   Security > Code scanning and on the OpenSSF Scorecard API.
4. Register the project for the OpenSSF Best Practices badge (<https://www.bestpractices.dev>).

## Check the result

```bash
gh api repos/alexandrust88/openbao-config-operator/rulesets --jq '.[] | [.name, .target, .enforcement] | @tsv'
gh api repos/alexandrust88/openbao-config-operator/actions/permissions
gh api repos/alexandrust88/openbao-config-operator --jq .security_and_analysis
gh api repos/alexandrust88/openbao-config-operator/immutable-releases
```

The Scorecard run on `main` (Security > Code scanning, tool "Scorecard") then reports Branch-Protection,
Token-Permissions, Pinned-Dependencies and SAST from these settings.
