---
title: OpenBao CRD test coverage gaps
description: "Compare CRD field evidence with live OpenBao tests and identify the next checks for credentials, policy boundaries and plugin behavior."
---

# OpenBao CRD test coverage gaps

Start with the fields that control who can sign in, what a credential grants and
when that access ends. A Ready condition alone cannot answer those questions.

## What the counts measure

The field ledger in `hack/coverage-evidence/spec-fields.csv` records 2,441 spec leaves
across 127 kinds. A leaf is a field path within one API version and kind. A map
counts once. The totals exclude status, enum alternatives and lifecycle transitions.

| Recorded evidence | Leaves | What to check next |
| --- | ---: | --- |
| `unknown` | 740 | These fields are on plugin-gated kinds. Check existing labs before adding tests. |
| `fixture` | 1,246 | Find an assertion that would fail if the adapter dropped the field. |
| `adapter-test` | 251 | Verify the plugin accepts the payload and enforces the requested permissions. |
| `admission-test` | 8 | Keep invalid inputs out of the cluster. |
| `readiness` | 1 | Link the provider key comparison for `PKIKey.externalKeyRef`. |
| `readback-test` | 118 | Exercise the resulting access or service behavior. |
| `behavior-test` | 77 | Of these, 51 cover `openbaoNamespace` in the namespace matrix. |

These are source references. For results from a specific commit, check the
[CI run and its live-kit artifacts](../verification.md#live-crd-coverage).
The ledger gate checks references to Go tests. It cannot cite a Python lab as a
behavior test. For example, the six LDAP kinds have 113 fixture references and 18
uncatalogued fields. The [LDAP lab](ldap-pki.md) tests logins, group access, lease
revocation and static credential rotation. Its field report counts fields present
on current, Ready and Synced objects. One login cannot validate every field on
those objects.

## Where evidence is weakest

The largest gaps are `KerberosAuthLDAPConfig` (30 fields without a reference),
`AzureAuthRole` (27), `CFAuthRole` (26) and `OktaAuthConfig` (25).
These counts identify gaps in the ledger. Some fields already have tests that
still need to be reviewed and linked.

The AWS and GCP role tests compare restricted IAM or compute identities with
broader simulated responses. They check that the adapter detects stale grants.
An actual cloud login still requires the corresponding plugin and provider.

## What to verify in a specific run

The [integration lab](../../tutorials/local-lab.md#choose-a-scenario) tests
behavior beyond the shared overlays. Check the commit and the per-profile results in
**shared kind lab**. Only selected profiles contribute evidence for that run.

| Profile | Evidence to look for | Limit |
| --- | --- | --- |
| [applications](../../tutorials/local-lab.md#test-applications-with-flux) | Flux revision, AppRole recovery, certificate login, SSH signing, TOTP, MFA, OIDC provider assignments and RADIUS policy checks | Chainsaw reports Kubernetes assertions. Check the combined log for the OpenBao API results. |
| [groups](ldap-pki.md#large-oidc-groups-and-permission-changes) | 300 direct group IDs per user, loss and restoration of inherited permissions, then 299 direct memberships | Fresh Keycloak logins only. Existing token revocation needs a separate check. |
| [ownership](ldap-pki.md#when-two-resources-claim-one-openbao-path) | Drift repair during contention, refusal to acquire an orphan under `Create`, and adoption through another connection | Uses a password policy. Destructive deletion guards vary by kind. |
| [ldap and freeipa](ldap-pki.md#follow-an-identity-from-login-to-certificate-encryption) | Foreign folder access denied, CSR signed for the right identity, old ciphertext rejected after a version change | The key is software-backed. FreeIPA supplies LDAPS identities only. |
| [pki](ldap-pki.md#pki-from-one-issuer-to-a-chain) | Replacement leaf accepted, retired leaf revoked, all six foreign CRL combinations rejected | OCSP and ACME probes run in root only. |
| [audit](ldap-pki.md#audit-device-lifecycle) | File mode, distinct HMACs, request and response delivery, guarded deletion | Two file devices on the active pod. No external log pipeline. |

## Where the shared overlays stop

The `fullFields` exceptions in `test/livekit/exceptions/` cover 24 leaves across
12 kinds. Matching them to the ledger gives 15 readback, three admission, three
adapter, two behavior and one readiness entry. These exceptions are separate from
enum exclusions and expected object failures.

- The three admission cases reject Kubernetes namespace selector
  `matchExpressions`. A successful OpenBao write would violate that contract.
- The [crypto lab](crypto-lab.md) compares a PKI key read from OpenBao with the
  provider public key. Preserve this independent check when updating the ledger.
- The combined tenant scenario encrypts a public certificate, rotates the transit
  key and checks both ciphertexts. A foreign ciphertext must fail authentication
  even when the caller can decrypt with its own same-named key. This checks tenant
  isolation separately from external-key provider behavior.

## Policy boundaries in the integration suite

`TestIntegrationAuthCredentials` checks `TokenRole` in root and a child namespace.
It requests tokens with exact and wildcard policy names, checks that explicit
denials take precedence, removes a wildcard and retries the same requests.

`TestAccess` narrows an `AccessGrant` to a single ServiceAccount and reads the
generated Kubernetes auth role. For `AccessLayout` and `AccessLevel`, it keeps
the same scoped tokens while changing a child namespace from write to read.
The test checks KV data, metadata and version permissions, then removes the
child assignment and finally deletes the layout. It queries effective
capabilities directly. The groups profile tests the separate OIDC login path.

## Annotations and access removal

| Annotation | Regression check | Expected result |
| --- | --- | --- |
| `obco.dev/paused` | `TestIntegrationIdentityEntityGuardedDeletion` | A paused create waits. Setting `false` resumes it. A later policy edit stays pending until the pause is removed. |
| `obco.dev/allow-destructive-delete` | `TestIntegrationIdentityEntityGuardedDeletion` and `TestTransitKeyDeleteNeedsAnnotation` | Removing approval blocks deletion. The entity survives a pause and an uppercase `TRUE`. Only the exact value `true` authorizes deletion. |
| `obco.dev/allow-disruptive-update` | `TestAccess` | After removing approval, a layout can narrow capabilities but cannot drop an assignment. Restoring approval lets the operator delete the child group, alias and policy. |

The entity integration test covers root and a child namespace. The Transit test
uses a fake OpenBao client. Namespace and server pause checks use the engine test
harness. A timed resume after unpausing those parents still needs live testing.

## Identity and cryptography

`TestIntegrationBuiltinAuth` reads back JWT and OIDC role restrictions after
removing a callback, scopes and claim mappings. It checks Kubernetes auth after
removing a namespace selector and a policy reference. These tests inspect stored
configuration. Use the identity labs to verify sign-in and the resulting access.

When OpenBao acts as the OIDC provider, `TestIntegrationIdentityOIDC` checks
the signing key, role, scope, assignment, client and provider together. It
removes one callback and then clears client and scope grants. The client ID
must survive the change.

When OpenBao acts as the OIDC provider, `TestIntegrationIdentityOIDC` checks
the signing key, role, scope, assignment, client and provider together. It
removes one callback and then clears client and scope grants. The client ID
must survive the change.

Adapter tests check OIDC credential rotation and a switch to JWKS, PKI role
restrictions on names and SANs, and reset of mutable Transit key settings.
The [PKI lab](ldap-pki.md#pki-from-one-issuer-to-a-chain) exercises issuance
and revocation independently.

## RabbitMQ lease lifecycle

Run the `rabbitmq` profile on a pushed branch with the lab workflow installed.

```sh
gh workflow run lab.yml --ref "$(git branch --show-current)" -f profile=rabbitmq
```

For a local run, follow the [lab prerequisites](../../tutorials/local-lab.md),
then run `make lab-up` and `make lab-rabbitmq` on a fresh cluster. The runner
installs the pinned AMQP client in a temporary Python environment. Use only a
disposable cluster. This example uses plain HTTP for broker management and
unencrypted AMQP over a local port forward.

The [broker resources](../../../examples/kind/rabbitmq/broker-access.yaml) enable
connection verification and restrict topic permissions. The
[workload](../../../examples/kind/rabbitmq/workload.yaml) logs in with Kubernetes
auth in root and two child namespaces. Each identity requests two leases.
A message must reach its own queue, while binding and publishing to another
tenant's topic must fail. After renewal and revocation of one lease, a new
connection with those credentials must fail and the second account must still
deliver messages. Delete the local lab with
`bin/kind delete cluster --name openbao-config-operator-lab`.

## Next live scenarios

| Priority and scope | Existing evidence | Acceptance check |
| --- | --- | --- |
| 1. `RabbitMQConfig` and `RabbitMQRole` | `TestIntegrationSecretsCredentials` disables connection verification. Confirm the [broker profile](#rabbitmq-lease-lifecycle) in CI. | Enable verification against a disposable broker. Issue credentials, allow one topic and deny another using `vhostTopics`. Revoke the lease and reject a new connection using the old credentials. |
| 2. `DatabaseConnection` and `DatabaseStaticRole` | `pluginVersion` and both `privateKeySecretRef` leaves have adapter assertions. Built-in plugins cannot demonstrate key-pair rotation. | Pin a compatible external plugin, verify the selected version, authenticate with the issued key and prove rotation invalidates the old key. Test `client_certificate` separately with a plugin that supports it. |
| 3. `RADIUSAuthConfig` and `RADIUSAuthUser` | 25 uncatalogued leaves. Payload tests cover fallback policy removal. LDAP and OIDC logins exercise different mounts. | Use a disposable RADIUS server. Compare mapped and unmapped users under `unregisteredUserPolicies`, rotate the shared secret and verify recovery without broadening access. |
| 4. `ConsulSecretsConfig` and `ConsulSecretsRole` | 16 uncatalogued leaves. Adapter tests check credential rotation and role narrowing. | Issue a scoped token using `consulPolicies`, verify allowed and denied KV prefixes, revoke the OpenBao lease and retry against Consul. |
| 5. `KerberosAuthConfig`, `KerberosAuthLDAPConfig` and `KerberosAuthGroup` | 46 uncatalogued leaves. Payload tests check keytab rotation and LDAP transport. FreeIPA over LDAPS exercises directory access. | Use a service principal and ticket to authenticate through the Kerberos mount. Check a mapped group, a wrong service principal and loss of access after group removal and fresh login. |

For each new scenario, retain the provider version, namespace, commit and named
assertion in CI. Keep credentials and issued tokens out of reports. Recheck the
inventory after schema changes with `go test ./test/coverageevidence -count=1 -v`.
