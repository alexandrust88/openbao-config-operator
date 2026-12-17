---
description: "Build, verify and publish signed OpenBao Config Operator releases, container images and Helm charts."
---

# Release process

This page is for maintainers. It covers versioning, how to cut a release, backports, the support window and the
deprecation policy. The release workflow itself (build, scan, sign, attest, publish) is
[`.github/workflows/release.yml`](../../.github/workflows/release.yml); how users verify a release is in
[SECURITY.md](../../SECURITY.md#verifying-releases).

## Versioning

One version number covers the image, the Helm chart, `install.yaml` and `crds.yaml` of a release. Tags are
`vX.Y.Z` or `vX.Y.Z-prerelease` and follow [Semantic Versioning 2.0](https://semver.org): no leading zeros in
numeric identifiers (`v1.2.3-rc.1`, not `v1.2.3-rc.01`) and no build metadata (`+...`), which OCI tags cannot
carry. The release workflow checks the tag (`hack/release/check-version.sh`) and packages the chart with it before
anything is pushed.

The project version and the API version are separate:

| project version | API versions | compatibility promise |
|-----------------|--------------|-----------------------|
| `1.y.z` (now, from the first release 1.0.0) | `v1alpha1` | fields can still change in a minor release; changes are called out in the release notes and follow the [deprecation policy](#deprecation-policy) for alpha |
| `1.y.z`, later | `v1alpha1` and `v1beta1` served | `v1beta1` added as a schema-compatible version ([ADR 0020](../adr/0020-crd-versioning-without-webhooks.md)); `v1alpha1` stays the storage version for at least one minor |
| once `v1beta1` is the storage version | `v1beta1` (then `v1`) as storage version | beta deprecation rules apply |

Conditions for adding `v1beta1` (tracked in the [roadmap](roadmap.md)):

- the API group domain is final ([BL-001](../project/backlog.md#bl-001-pick-an-owned-api-group-domain-before-the-first-release));
- two consecutive minor releases without a breaking change to `v1alpha1`;
- the no-write and default conformance gates pass for every built-in kind;
- a migration guide for `v1alpha1` objects exists and the storage version migration is tested.

### How the version is chosen

Pull requests are squash-merged: their title becomes the commit subject and their description the commit body. The
title is a [conventional commit](https://www.conventionalcommits.org) (enforced by
[`pr-title.yml`](../../.github/workflows/pr-title.yml)), and footers such as `BREAKING CHANGE:` or `Release-As:` go
at the end of the pull request description. [release-please](https://github.com/googleapis/release-please) reads
those commits:

| commit | release |
|--------|---------|
| `fix:`, `perf:` | patch |
| `feat:` | minor |
| `feat!:`, `fix!:` or a `BREAKING CHANGE:` footer | major |
| `docs:`, `chore:`, `ci:`, `test:`, `refactor:`, `build:`, `style:` | no release on their own |

The configuration is in [`.github/release-please-config.json`](../../.github/release-please-config.json) and the
current version in [`.github/.release-please-manifest.json`](../../.github/.release-please-manifest.json). To force
a version, for example a release candidate, end the description of the next pull request with a
`Release-As: 1.1.0-rc.1` footer; edit the description before you merge, because the squash commit copies it.

release-please runs only when the `release-please` environment has the GitHub App configured
([repository settings](#repository-settings-this-process-relies-on)). Without the app, the `Release pull request`
job of [`release-please.yml`](../../.github/workflows/release-please.yml) logs "release-please skipped" and opens
no pull request. The app is not configured yet, so releases follow the
[manual path](#cutting-a-release), and the maintainer chooses each version by the same rules.

## Repository settings this process relies on

Set these once when the repository is created:

- Pull requests: allow squash merging only; default squash commit message "Pull request title and description".
- A ruleset on `main` and `release-X.Y`: require pull requests, the `ci` jobs and `Conventional commit title`, and
  block force pushes. Approvals are required only once there are two maintainers
  ([solo and strict mode](github-settings.md#solo-and-strict-mode)). Only the bypass list (the repository admin
  role, which on a personal repository is the owner) may create `release-X.Y` branches.
- Release immutability on: a published release cannot be changed.
- A tag ruleset on `v*`: only the bypass list (the repository admin role, which on a personal repository is the
  owner) may create tags; tags cannot be updated or deleted.
- Environment `release`, with the owner as required reviewer, for every publishing job, and the environment
  secrets `HELM_SIGNING_KEY` and `HELM_SIGNING_PASSPHRASE` ([chart signing key](#chart-signing-key)).
- Environment `release-please`, limited to `main` and `release-X.Y`. Optional, recommended: a GitHub App with
  contents and pull-requests write, its client id in the environment variable `RELEASE_APP_CLIENT_ID` and its key
  in the environment secret `RELEASE_APP_PRIVATE_KEY`. Without the app, release-please opens no release pull
  request (a pull request opened with `GITHUB_TOKEN` would start no workflows, so required checks would never
  report on it), and releases follow the manual path in [cutting a release](#cutting-a-release).
- Discussions on, with the categories Announcements, Q&A, Ideas and Show and tell.
- Private vulnerability reporting on.

## Release tag signing

Choose one dedicated Ed25519 signing key. Keep the private key on the maintainer's machine.
For a new key, use a passphrase when prompted. Skip generation if you already have a
dedicated key. Run these commands from the repository checkout.

```bash
key="$HOME/.ssh/openbao-release"
ssh-keygen -t ed25519 -f "$key" -C openbao-release
ssh-keygen -lf "$key.pub"
gh variable set RELEASE_SSH_PUBLIC_KEY --body "$(awk '{print $1, $2}' "$key.pub")"
```

Check the fingerprint before registering the public key. To rotate, repeat the setup with
a new key path between releases. Changing the variable affects reruns of older tags.
GitHub's Verified badge is optional. The workflow verifies the tag locally against the
repository variable and fails closed if it is missing. This key is independent of the
Helm signing key. Restrict changes to Actions variables to trusted administrators.

## Platform provenance

The [platform workflow](../../.github/workflows/platform-provenance.yml) runs separately
from the build. It checks GitHub's attestation for the index against the release workflow,
tag and commit. It resolves each Linux platform digest from the registry, signs a GitHub
provenance attestation for that digest and verifies the returned bundle. Both platforms
must pass before the chart can publish.

The original [SLSA GitHub generator](https://github.com/slsa-framework/slsa-github-generator)
is archived. The [watcher workflow](../../.github/workflows/slsa-provenance.yml) runs the
checksum-pinned [SLSA attester](https://github.com/slsa-framework/attester) on a fresh runner
without checking out repository code. It hashes the files in the completed `dist` artifact
and signs provenance before GitHub publication. Download `slsa-watcher` from the release run
while its Actions artifacts are retained. The immutable release separately carries GitHub
provenance in `openbao-config-operator.intoto.jsonl`. Neither job establishes SLSA Build L3
or draft L4 compliance.

### Verify an immutable release with Conforma

The independent release checks run [Conforma](https://conforma.dev/docs/cli/signing.html)
against the digest in the verified chart SBOM. The verifier uses Conforma’s built-in
signature checks and requires signed SPDX, CycloneDX and SLSA v1 predicates on the index
and both platform images. The certificate must identify the release workflow and tag.
To repeat this check for one release, run the following command from the checkout.

```bash
gh workflow run conforma.yml --ref main -f tag=v1.0.0
```

## Before the first release

Do both steps for the first release, 1.0.0, unless the image and chart packages are already public, and again when
the repository moves to a new owner.

1. **Rehearse in a fork.** Fork the repository into a throwaway account, enable Actions in the fork, run `hack/github/apply-settings.sh` against
   it, configure its release signing public key, push a signed throwaway tag such as `v0.0.1-rehearsal.1` and let the release workflow run to the end. Check the
   release page and the packages, then run
   `REPOSITORY=<owner>/openbao-config-operator hack/release/verify-release.sh v0.0.1-rehearsal.1`. Delete the fork and
   its packages afterwards; nothing it published is used.
2. **Make the packages public after the first release.** New packages are private, so the
   image and chart of the first release cannot be pulled anonymously. When the release workflow has finished, open the
   owner's Packages tab, set the `openbao-config-operator` image package and the
   `charts/openbao-config-operator` chart package to public (Package settings > Change visibility), and connect
   both to this repository. Then run `hack/release/verify-release.sh v1.0.0` from a machine that is not logged in to
   `ghcr.io`.

## First release after the API rename (1.0.0)

1. **Force the version.** `.github/.release-please-manifest.json` still names a withdrawn pre-release, so end the
   description of the pull request that cuts the release with the footer `Release-As: 1.0.0`. On the manual path,
   set the manifest to `1.0.0` in the changelog pull request.
2. **Release** as in [cutting a release](#cutting-a-release), and verify it.
3. **Pin the GitOps example to the published chart**, in one pull request after the release workflow has finished,
   because the Flux digest exists only once the chart is pushed:
   - `gitops/argocd/applications/gitops-operator.yaml`: `targetRevision: 1.0.0`;
   - `gitops/flux/operator/source.yaml`: `tag: 1.0.0` and the `digest` of the published OCI chart
     (`crane digest ghcr.io/alexandrust88/charts/openbao-config-operator:1.0.0`);
   - `hack/lab/gitops/test_argocd.py`: the asserted `targetRevision`;
   - the copies of these files inlined in `docs/guides/argocd.md` and `docs/guides/flux.md`, which
     `TestInlinedExampleMatchesFile` in `make test-docs` compares with the files.

## Chart signing key

The `chart` job signs the Helm chart with a dedicated GPG key: `helm package --sign` writes
`openbao-config-operator-<version>.tgz.prov`, which the release uploads next to the chart and pushes as a layer of
the OCI chart, and `artifacthub.io/signKey` names the key's fingerprint and its public key on GitHub Pages
(`/charts/pgp-public-key.asc`, served from `.github/pgp-public-key.asc`). Artifact Hub shows the chart as signed
when that `.prov` file exists. The job fails when either secret is missing or when the signature does not verify
with the committed public key, so set the key up before the next tag:

```bash
gpg --quick-gen-key "openbao-config-operator chart signing key" rsa4096 sign never
FPR=$(gpg --with-colons --list-secret-keys "openbao-config-operator chart signing key" | awk -F: '$1 == "fpr" {print $10; exit}')
echo "$FPR"
gpg --armor --export-secret-keys "$FPR" | gh secret set HELM_SIGNING_KEY --env release --repo alexandrust88/openbao-config-operator
gh secret set HELM_SIGNING_PASSPHRASE --env release --repo alexandrust88/openbao-config-operator
gpg --armor --export "$FPR" > .github/pgp-public-key.asc
```

`gpg` asks for a passphrase when it creates the key and again when it exports it; `gh secret set
HELM_SIGNING_PASSPHRASE` prompts for the same passphrase, so it stays out of the shell history. Merge
`.github/pgp-public-key.asc` through a pull request before you tag: the release checks out the tagged commit and
verifies against that file, and `pages.yml` publishes it. Keep an offline backup of the private key and of the
revocation certificate that `gpg` writes to `~/.gnupg/openpgp-revocs.d/`.

The key has no expiry on purpose: Helm rejects a signature whose key has expired by the time it verifies, so an
expiry date would break `helm install --verify` for every published chart. To rotate, generate a new key the same
way, set both secrets again, and write both public keys into the committed file
(`gpg --armor --export "$OLD_FPR" "$FPR" > .github/pgp-public-key.asc`), so charts signed with the old key still
verify. If the old key leaked, revoke it, drop it from the file and say in the release notes which versions it
signed; their cosign signatures still verify.

## Cutting a release

Both paths create a protected release tag. The publish workflow checks the original push event
for tag creation. To retry a failed run, rerun it in Actions. Moving an existing tag fails the check.

With release-please, a
maintainer merges the release pull request. On the manual path, a maintainer writes the changelog entry and pushes
the tag. Steps 2 and 5 differ by path.

1. **Check main.** The latest `ci`, `e2e` and nightly `conformance` runs on `main` are green, and no
   `priority/critical-urgent` issue is open for the release.
2. **Prepare the changelog entry.**
   - With release-please: review the open release pull request, titled `chore(main): release X.Y.Z`. Check that
     the version is what you expect and that `CHANGELOG.md` reads well. Edit the entries in the pull request if
     needed.
   - On the manual path: open a pull request that adds a `## [X.Y.Z](<release URL>) (<date>)` section at the top of
     `CHANGELOG.md`, with the user-visible changes, and sets `.github/.release-please-manifest.json` to `X.Y.Z`, so
     release-please starts from this version once the app is configured.

   Do not edit released entries later. Every breaking change and deprecation must be in the entry with what users
   must do.
3. **Label merged pull requests.** The GitHub release notes are generated from pull request labels
   ([`.github/release.yml`](../../.github/release.yml)). Make sure the merged pull requests have a `kind/*` label.
4. **Dry-run when the release pipeline changed.** Run the `release` workflow by hand (`workflow_dispatch`) with
   version `vX.Y.Z-dryrun`. It builds, scans, signs with a throwaway key and verifies everything, and publishes
   nothing. Locally, `make release-dry-run` does the same.
5. **Merge the pull request from step 2** (squash), and wait until the `ci` and `e2e` runs on its merge commit are
   green.
6. **Sign the merge commit's tag.** Complete [release tag signing](#release-tag-signing) first.
   Fetch without tags and confirm that the commit printed below matches step 5.

   ```bash
   git fetch --no-tags origin main
   git log -1 --format='%H %s' origin/main
   ```

   Replace `vX.Y.Z` with the release version. Verify locally before pushing because
   the [tag ruleset](github-settings.md#release-tags-tag-ruleset) blocks changes to existing tags.

   ```bash
   (
     set -e
     tag=vX.Y.Z
     key="$HOME/.ssh/openbao-release"
     commit=$(git rev-parse origin/main)
     git -c gpg.format=ssh -c user.signingkey="$key" tag -s "$tag" -m "$tag" "$commit"
     export RELEASE_SSH_PUBLIC_KEY
     RELEASE_SSH_PUBLIC_KEY=$(gh variable get RELEASE_SSH_PUBLIC_KEY)
     hack/release/verify-tag.sh "$tag" "$commit"
     git push origin "refs/tags/$tag"
   )
   ```
7. **Watch the release workflow and approve its jobs.** It runs CI and e2e on the tagged commit, checks the version,
   verifies ancestry on protected `main` or the matching protected `release-X.Y` branch, refuses to
   overwrite an existing release (and stops when it cannot tell), builds the multi-arch image, scans it, signs the
   image, chart and checksums with keyless cosign, signs the chart with the GPG chart signing key, attests the
   SBOMs and the provenance ([forms and SLSA levels](../security/hardening.md#verify-the-release)), and creates
   the GitHub release with the generated notes. The `image`, `chart`, `ocm`, `assets` and `release` jobs each wait for an
   approval in the `release` environment; before the first
   approval, check that the run's commit is the one from step 6. After tag and version verification, the workflow
   marks the release pull request `autorelease: tagged` so the next release pull request can open; on the
   manual path it finds no release pull request and stops.

   Releases run one at a time (concurrency group `release`). GitHub keeps only one waiting run per group, so a
   third tag pushed while one release runs and another waits cancels the waiting one: push the next tag after the
   previous release has finished.
8. **Verify** the published release from a machine that is not logged in to `ghcr.io`. The script needs cosign v3,
   crane, jq, yq, curl and Helm v4, because Helm v3 cannot read the armoured chart signing key; `make helm` downloads
   the pinned Helm v4 into `bin/`:

   ```bash
   make helm
   HELM="$PWD/bin/helm" hack/release/verify-release.sh vX.Y.Z
   ```

   With `ASSETS_DIR` set to a directory that holds the downloaded release assets, the script also checks the
   signed checksums, the provenance and the examples bundle.

9. **Announce** in Discussions (Announcements) with a link to the release, and note breaking changes and
   deprecations in a separate paragraph.

The `ocm` job of the release workflow publishes the OCM component version of the release to `ghcr.io/<owner>/ocm`
once the image and the chart are signed: `hack/ocm/component.sh` fills `release/component-constructor.yaml` with the
pushed digests, checks it with `ocm`, refuses to overwrite a published version and pushes it, and the job signs and
attests the component descriptor with keyless cosign. `hack/ocm/verify.sh vX.Y.Z` verifies it, and
`make release-dry-run` (or `make ocm-dry-run` on its outputs) proves the whole step, including an
`ocm transfer --copy-resources` round trip, against local registries.

The `assets` job also builds the examples bundle, `examples-<version>.tar.gz`, with
`hack/release/examples-bundle.sh`: the curated examples (`examples/`) and the generated samples
(`examples-generated/`) of the tagged commit, at their repository paths, so users get examples that match the CRDs
of the release without cloning the repository. Files that git ignores are never packed, so local files such as
`examples/live/params/params.env` do not ship, and the version placeholders that the docs use are replaced with the
version and tag of the release. The archive is reproducible (sorted entries, the commit time as modification time,
owner 0:0, `gzip -n`) and is built before the checksums, so `sha256sums.txt`, its signature and the provenance cover it. Users
download it from `https://github.com/alexandrust88/openbao-config-operator/releases/download/<tag>/examples-<version>.tar.gz`.
`hack/release/verify-release.sh` with `ASSETS_DIR` checks that the bundle is listed in `sha256sums.txt`, is covered by
the provenance and holds only those two directories, and `make release-dry-run`
builds it twice and fails unless both archives are identical.

If the release workflow fails after the tag is pushed, fix the cause on `main` and release the next patch
version. Never move or reuse a tag: published artefacts are immutable, and users may have pinned the digest.

### Residual risk: the release gate lives in the tagged workflow

A tag push runs `release.yml` as it is in the tagged commit, and the `environment: release` lines that make the jobs
wait for approval are part of that file. A maintainer, or anyone holding a maintainer's push credentials, can tag a
commit that is not on `main` and whose `release.yml` drops the ancestry check and environment; that run signs with the same identity
as a reviewed release (`release.yml@refs/tags/vX.Y.Z`), because keyless signing needs no environment secret. The
tag ruleset limits who can push `v*` tags; it does not check that the tagged commit was reviewed.

Until that changes, the approver checks before approving: the run's commit is on `main` (or on the `release-X.Y`
branch for a backport) and is the release pull request's merge commit, and the run shows the jobs waiting for the
`release` environment. In solo mode the same maintainer tags and approves, so this review is not independent.

Backlog: release through `workflow_dispatch` on `main`. A dispatched workflow on `main` (reviewed under the `main`
ruleset) would check the version, create the tag itself and publish, and verifiers would pin the signer identity to
`release.yml@refs/heads/main` with the `workflow_dispatch` trigger, so a workflow file outside `main` could no longer
produce a trusted signature. This changes the identity every verifier and admission policy pins, so it waits for a
release with a migration note.

## Backports

- Release branches are named `release-X.Y` and are created from the release tag when the first backport is needed:

  ```bash
  git switch -c release-X.Y vX.Y.0
  git push origin release-X.Y
  ```

- Only fixes are backported: bugs, security fixes and documentation corrections. Features, new kinds, new fields and
  dependency upgrades that are not security fixes are not backported. A CRD change is backported only to fix a
  validation rule that rejects valid specs.
- Mark a merged fix with `backport/candidate`. Cherry-pick it with `git cherry-pick -x` into a pull request against
  `release-X.Y`, keeping the original conventional-commit title.
- release-please also runs on `release-X.Y` branches and opens a `chore(release-X.Y): release X.Y.Z` pull request.
  Release it as above, tagging the merge commit on the release branch.
- Backports go only to minors inside the [support window](#support-window).

## Support window

### Operator releases

The latest two minors are supported: the latest minor gets every fix, and the previous minor gets security fixes
until three months after the next minor is released.

This matches [SECURITY.md](../../SECURITY.md#supported-versions); change both together.

### OpenBao versions

OpenBao has no long-term-support releases, so the operator follows the upstream minors. Which minors an operator
minor supports, and when a minor is added or dropped, is stated once in
[compatibility](../reference/compatibility.md#openbao). When OpenBao releases a new minor: add its snapshot with
`hack/apicoverage/snapshot.sh`, classify the new paths, run `make test-integration` against it, move the pin
(`BAO_VERSION` in `inventory/tools.mk`), and ship support in the next operator minor. Announce a dropped minor in the
release notes of the operator minor before.

### Kubernetes versions

The supported Kubernetes versions and when the chart's `kubeVersion` may move are in
[compatibility](../reference/compatibility.md#kubernetes); raise `kubeVersion` only in a minor release, with a
release note.

## Deprecation policy

The goal is that no user is surprised by a removal. Everything deprecated is listed in the release notes of the
release that deprecates it and again in the release that removes it.

### CRD fields

| API version | rule |
|-------------|------|
| `v1alpha1` | a field to be removed or renamed is deprecated first and kept for at least one minor release ([Upgrade](../operate/upgrade.md#api-compatibility)); a renamed field keeps working under its old name during that release |
| `v1beta1` | a deprecated field is kept for at least three minor releases or nine months, whichever is longer |
| `v1` | fields are not removed; a removal needs a new API version |

How to deprecate a field:

1. Start its doc comment with `Deprecated: use <field> instead; removed in <version>.` so `kubectl explain` and the
   API reference show it.
2. Keep reading it: the adapter maps the old field to the new one when only the old one is set. A CEL rule may
   reject setting both.
3. Add the deprecation to the release pull request's changelog entry with the migration step.

Making a mutable field immutable, narrowing an enum or tightening validation so that accepted objects are rejected
counts as a removal and follows the same rule, unless OpenBao already rejects those values.

### Defaults

A default changes only in a minor release and is always called out. Changing `creationPolicy`, a kind's default
`deletionPolicy` or the destructive-delete guard needs an ADR ([ADR 0004](../adr/0004-creation-and-deletion-policy-defaults.md),
[ADR 0015](../adr/0015-create-and-orphan-by-default.md)).

### API versions

Following the Kubernetes deprecation policy, once `v1beta1` exists: `v1alpha1` is served next to it for at least one
minor release, then deprecated (the CRD version gets `deprecated: true` and a `deprecationWarning`), and stops being
served only after a release note told users to run the storage version migration in [upgrade.md](../operate/upgrade.md).
A deprecated beta version is served for at least three minor releases or nine months.

### Manager flags, chart values and metrics

Deprecated one minor release ahead: the old flag or value keeps working, the manager logs a warning at start-up,
and the chart's `values.schema.json` description says what replaces it. Metric names and labels are treated like
API fields, because users alert on them.

## Security releases

Vulnerabilities are handled as described in [SECURITY.md](../../SECURITY.md). The fix is prepared in a GitHub
security advisory's private fork, released as a patch on every supported minor at the agreed disclosure time, and
the advisory is published with the release. Do not mention the vulnerability in public issues, pull request titles
or commit messages before then.

## Cadence

Minor releases roughly every six to eight weeks when there are features to ship; patch releases whenever a fix is
ready. A release is never cut to meet a date with failing gates.


## Published chart smoke test

After a successful tag release, `verify-release` authenticates the release assets,
then installs the downloaded chart on a disposable kind cluster with Helm provenance
verification. The deployment must roll out and every selected manager container must
be Ready with the digest from the verified installer. An empty pod list fails the check.
The job deletes the cluster on exit.

To repeat this check, run `verify-release` on protected `main` with an explicit release
tag. Scheduled rescans skip cluster creation. A failure after publication requires
investigation and does not roll back the release.
