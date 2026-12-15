---
description: "Test a signed OpenBao Config Operator image in kind with Kyverno or Sigstore Policy Controller. Reject the wrong signer and missing provenance or SBOM attestations."
---

# Verify OpenBao Config Operator releases at admission

Use an admission policy to check the operator image before a Pod runs. The examples trust
GitHub Actions as the issuer and the repository's `release.yml` workflow at the exact
`v1.0.0` tag. The lab pins the [published release](https://github.com/alexandrust88/openbao-config-operator/releases/tag/v1.0.0)
by digest so it can test the same signatures on every run.

| Controller | Scope and checks |
| --- | --- |
| [Kyverno](https://kyverno.io/docs/policy-types/image-validating-policy/) | Pods in `obco-system` must have a single digest-pinned operator container, a release signature, signed SLSA provenance and a signed SPDX SBOM. The example excludes init containers, sidecars and ephemeral containers. |
| [Sigstore Policy Controller](https://docs.sigstore.dev/policy-controller/overview/) | In namespaces labeled `policy.sigstore.dev/include=true`, the controller resolves tags to digests. The policy requires signed SLSA and SPDX attestations in Sigstore bundle format. The lab denies images with no matching policy. |

## Run the admission tests

From a repository checkout, use Docker, Go, Make, kubectl, Bash, curl and shasum.
The lab downloads the controllers and contacts GHCR and Sigstore. Run either command
to create an isolated kind cluster with its own kubeconfig.

```bash
hack/e2e/release-admission.sh kyverno
hack/e2e/release-admission.sh sigstore
```

The test submits server-side dry-run Pods. No operator credentials or OpenBao server
are needed. Expect a denial for an unrelated image and admission for the published
operator. Kyverno also rejects a tag-only reference. The test then changes the required
SBOM type, provenance type and signing workflow separately. Each change must cause a
policy denial. Restoring the original policy must admit the same digest again.

A webhook timeout or registry outage fails the test. Check connectivity to GHCR and
Sigstore before changing the policy. The script deletes its cluster on exit.

## Adapt the examples

Review [the release verification procedure](hardening.md#verify-the-release) and select one
policy from [config/admission](https://github.com/alexandrust88/openbao-config-operator/tree/main/config/admission).
Start in a dedicated test namespace. Limit who can edit policies and namespace labels.
For Kyverno, adjust the namespace selector to match your operator namespace. For Sigstore,
review the cluster-wide policy set and no-match setting before opting in a namespace.

Change the trusted workflow tag and the pinned image together when upgrading. Plan the
rollout so that replacement Pods for the previous release can still start during a rollback.
These checks establish who signed the evidence. They do not determine whether an image is
free of vulnerabilities.
