---
title: Run external-key and PKI regression tests in GitHub Actions
description: "Run Kubernetes integration tests for OpenBao external keys, software HSMs, certificate issuance and tenant isolation on disposable GitHub-hosted runners."
---

# Run external-key and PKI regression tests in GitHub Actions

Use the **crypto lab** workflow to test the operator with software HSMs and certificate clients.
GitHub-hosted runners build the test images and create disposable kind clusters. You do not need
Docker, Kubernetes or provider accounts on your workstation. No repository secrets are required.

## Select a profile

| Profile | Deployment | Trigger |
| --- | --- | --- |
| `bouncyhsm` | Network PKCS#11 simulator with persistent storage and three OpenBao raft nodes | Relevant pull requests, weekly schedule and manual runs |
| `softhsm` | Direct PKCS#11 library and persistent token storage on one OpenBao node | Relevant pull requests, weekly schedule and manual runs |
| `pki` | cert-manager, trust-manager, lego, OpenSSL and step CLI interoperability | Integration lab for affected PRs and nightly runs, crypto lab weekly and manually |
| `nethsm` | Nitrokey's test container and its PKCS#11 module | NetHSM harness pull requests, weekly schedule and manual runs |
| `all` | All four profiles, each on a separate runner | Manual runs |

SoftHSM uses a local token store. Its profile does not claim shared-HSM availability or raft
failover coverage. BouncyHSM provides the shared provider topology. NetHSM is a separate
compatibility check; an unsupported operation fails the job rather than being silently skipped.
None of these simulators proves the physical protections or certification of a hardware HSM.

The `pki` job runs the same `make lab-pki` target as the integration lab.
It checks cert-manager authentication, issuance, explicit renewal and recovery
after TLS Secret deletion in root, `lab-pki` and `lab-pki-2`. Each namespace
has an independent CA. A signed CRL must reject the superseded certificate,
accept its replacement and fail to validate certificates from both other tenants.
See [how the certificate checks work](ldap-pki.md#pki-from-one-issuer-to-a-chain).

Root-only probes cover CA trust rollover with TLS handshakes, ACME HTTP-01,
CRL and OCSP status, and intermediate signing by the step CLI in a pinned
container. The step probe uses the CLI directly. It does not exercise the step-ca
HTTPS API. The harness calls OpenBao's operational API for external CSR signing
and import because `PKIIssuer` does not model an external signing service.

The HSM profiles pair incorrect-credential rejection with successful authentication at the provider
interface (PKCS#11 or NetHSM REST); they do not test an incorrect PIN in the OpenBao external-key
configuration. The checks run in the root and `lab-alpha` OpenBao namespaces, each with its own
external-key configuration:

- the transit key's external-key binding, and the PKI key's subject key identifier, match the provider key;
- signatures and the root CA public key match the provider public key;
- a reference to a missing key, or from `lab-alpha` to the root namespace's configuration, leaves the
  resource not ready with a "does not exist" error, and a mount without a grant cannot use the key;
- deleting the consumer resources removes them from OpenBao but not from the provider. BouncyHSM and
  SoftHSM then sign, verify, encrypt and decrypt with the provider keys through `pkcs11-tool`; NetHSM
  reads both keys through its REST API. Recreated transit keys decrypt ciphertext from before the deletion;
- orphaned resources stay in OpenBao after their custom resource is deleted.

The BouncyHSM test stops the provider and confirms the outage through an independent PKCS#11
session. External signing must fail with a device error or a server deadline error while a local
Transit key on the same mount still signs. A client timeout fails the test. The lab then verifies
recovery after restarting the provider and OpenBao, and repeats cryptographic operations through
another raft leader. NetHSM uses RSA-OAEP and RSA-PSS;
BouncyHSM and SoftHSM exercise AES-GCM and EC signing. Provider restart coverage is specific to
BouncyHSM; NetHSM's test container is disposable, not a persistence or HA test.

OpenBao uses the lab CA and HTTPS. BouncyHSM's simulator RPC and administration API stay inside the
isolated kind network; they are not exposed as production services. NetHSM uses its bootstrapped
certificate for HTTPS and a pinned certificate fingerprint for the PKCS#11 client.
NetHSM authenticates each session separately. The lab mounts the generated operator
credential in a read-only configuration file from an immutable Kubernetes Secret so
OpenBao can look up keys in new sessions. The administrator credential stays with the
provisioning process.

## Run the workflow

On pull requests, [the workflow](../../../.github/workflows/crypto-lab.yml)
selects `bouncyhsm` and `softhsm` for changes to its own file, the shared HSM
harness, `hack/lab/gitops/diagnostics.py`, or the external key tests in
`test/kind` and `test/integration`. It also watches the type and controller files
for `PKIKey`, `PKIIssuer` and `TransitKey`. Changes confined to `hack/lab/nethsm/` run only
`nethsm`. Changes to that directory alongside other files run all three HSM profiles.
For a chart-only change, dispatch a manual run. Changes to PKI code and
fixtures also select `pki` in the [integration lab](../../tutorials/local-lab.md#choose-a-scenario).

For a manual run, open **Actions → crypto lab → Run workflow**, select your branch and profile.
GitHub requires the workflow file to exist on the default branch before manual dispatch is available.
The pull-request trigger can validate a newly introduced workflow before that merge.

With GitHub CLI, replace `YOUR_BRANCH` with the pushed branch:

```bash
gh workflow run crypto-lab.yml --ref YOUR_BRANCH -f profile=all
gh run list --workflow crypto-lab.yml --limit 5
```

Use the run ID from that list to watch the run and download its reports:

```bash
gh run watch RUN_ID --exit-status
gh run download RUN_ID --dir crypto-results
```

Each profile has its own result in the run summary. The workflow limits concurrent profiles to
two runners and cancels superseded pull-request runs. It does not cancel unrelated workflows.

## Interpret the result

A successful deployment is only a prerequisite. The test scripts must verify the resulting
cryptographic operations and lifecycle behaviour. Review the profile log for the assertions that
ran; do not treat a Pod's `Ready` condition as evidence of signing or encryption.

The workflow preserves the integration log for seven days and collects pod status on failure when
the cluster kubeconfig exists. Earlier validation and tool-install failures remain in the Actions
step logs; they may have no downloadable artifact. It does not upload kubeconfigs,
provider state, token stores, private keys or Kubernetes Secrets. Failure does not disable cleanup:
the disposable cluster is deleted by an unconditional cleanup step before the result summary.

A failed HSM profile prints the stage that failed. For PKCS#11 calls it adds the failing step and
the `CKR_*` code or `pkcs11-tool` key-lookup error; PINs and API payloads are never printed.
A failed provider compatibility test is distinct from an operator reconciliation failure. Keep the
OpenBao, plugin and simulator versions with the failure report. The untested
KMS-backed PKI key reuse workflow is recorded in [Known limitations](../../reference/limitations.md).
Do not replace the requested external key with a generated local key to make a test pass.

## Maintain the fixtures

Explicit harness container references are digest-pinned. Helm charts are version-pinned, and the
cert-manager and trust-manager images are digest-pinned to their chart version. Builds that download source archives verify their
checksums. Update an archive version and its checksum together, then run the affected profile.
The plugin hash that OpenBao checks on registration is read from the image built for the run, so it
needs no manual update.
Renovate tracks supported image and chart declarations; an update still needs the live CI result.

For the full distinction between fixture presence, API readback and functional proof, see the
[verification guide](../verification.md). The [local lab](../../tutorials/local-lab.md) remains
available for contributors who choose to run the other profiles on their workstation.
