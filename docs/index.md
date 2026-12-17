---
title: GitOps configuration for OpenBao on Kubernetes
description: Manage OpenBao policies, auth methods, secrets engines and tenant namespaces with typed Kubernetes resources and GitOps.
hide:
  - navigation
  - toc
---

<div class="obco-hero" markdown>

# Manage OpenBao configuration with Kubernetes and GitOps

Declare OpenBao policies, auth methods, secrets engines and tenant namespaces as Kubernetes
custom resources. OpenBao Config Operator reconciles them against a server you already run.
You manage the server’s deployment, initialisation, unsealing and upgrades separately.
{ .obco-hero__pitch }

[Quickstart on kind](get-started/quickstart.md){ .md-button .md-button--primary }
[Install on a cluster](get-started/install.md){ .md-button }

[Connect an existing server](get-started/connect.md) · [API reference](reference/api/index.md) · [Example manifests](reference/examples/index.md)

</div>

## Choose a task

| Goal | Start here |
|------|------------|
| Check a release before deployment | [Verify signatures and SBOMs](security/hardening.md#verify-the-release) and [enforce admission with Kyverno or Sigstore](security/release-admission.md) |
| Find a CRD for an OpenBao API path | [Kind catalogue](kinds.md) and [API coverage](api-coverage.md) |
| Write a policy and grant access to a workload | [ACL policies](guides/policies.md) and [Kubernetes authentication](guides/kubernetes-auth.md) |
| Map identity provider groups to OpenBao policies | [JWT and OIDC authentication](guides/jwt-oidc-auth.md) |
| Isolate two teams on one server | [Tenant onboarding tutorial](tutorials/tenant-onboarding.md) and [namespace boundaries](guides/namespaces-and-tenants.md) |
| Deploy configuration from Git | [Argo CD](guides/argocd.md) or [Flux](guides/flux.md) |
| Diagnose a resource that is not ready | [Status and events](reference/status-and-events.md) and [troubleshooting](operate/troubleshooting.md) |

## Why this operator

A platform team can delegate policy changes without sharing an administrator token. For example,
a team declares an [`ACLPolicy`](reference/api/sys-aclpolicy.md) in its Kubernetes namespace.
Its `spec.connectionRef` selects a [`BaoConnection`](reference/api/core-baoconnection.md).
The operator uses that connection’s permissions to write the policy in OpenBao. The team can
confirm the policy was applied by checking [the status conditions](reference/status-and-events.md#observedgeneration).
Both `Ready` and `Synced` must be `True` for the policy’s current generation.

[Follow a reconciliation](architecture.md) · [Compare approaches](concepts/why.md) · [Architecture decisions](adr/README.md)

!!! note "Before using the operator in production"
    Check [compatibility](reference/compatibility.md), [known limitations](reference/limitations.md)
    and the [hardening guide](security/hardening.md). The API is `v1alpha1`. Fields can change
    in a minor release under the [deprecation policy](reference/compatibility.md#deprecation-policy).

## Features

<div class="grid cards" markdown>

-   :material-code-braces:{ .lg .middle } **Typed OpenBao configuration**

    ---

    Look up a kind’s required fields, defaults and examples before writing a manifest.
    For paths without a typed kind, review the security implications of `BaoEndpoint`.

    [:octicons-arrow-right-24: API reference](reference/api/index.md)

-   :material-account-lock:{ .lg .middle } **Tenant connections**

    ---

    A `BaoServer` defines the server address and TLS trust. A tenant connection selects
    the server, authentication method and base OpenBao namespace.

    [:octicons-arrow-right-24: Connections](reference/connections.md)

-   :material-volume-off:{ .lg .middle } **No writes in steady state**

    ---

    With up to 5,000 objects in steady state, the load test recorded zero OpenBao writes
    and zero Kubernetes writes.

    [:octicons-arrow-right-24: Load testing](operate/load-testing.md#steady-state)

-   :material-timer-sync-outline:{ .lg .middle } **Scheduled drift checks**

    ---

    The operator periodically compares readable fields with the spec. You can set
    the interval per resource. Changes to write-only values in OpenBao are invisible.

    [:octicons-arrow-right-24: Constants and timings](reference/constants.md)

-   :material-import:{ .lg .middle } **Import existing configuration**

    ---

    `obc-import` reads a running OpenBao and writes custom resources in `Observe` mode, which reports drift and
    never writes. Switch them to `Manage` one at a time.

    [:octicons-arrow-right-24: Import existing OpenBao configuration safely](guides/import.md)

-   :material-shield-check:{ .lg .middle } **Conservative defaults**

    ---

    By default, the operator requires explicit adoption of existing objects and leaves
    objects in OpenBao when you delete their Kubernetes resources.

    [:octicons-arrow-right-24: Security](security.md)

</div>

## See the operator in action

[Choose a lab](tutorials/local-lab.md#choose-a-scenario) to run in GitHub Actions or on a disposable kind cluster.
Each scenario checks the outcome from the perspective of an application or operator.

- [Change group access](project/labs/ldap-pki.md#large-oidc-groups-and-permission-changes) and see which permissions a Keycloak user with 300 memberships retains.
- [Follow an LDAP or FreeIPA login](project/labs/ldap-pki.md#follow-an-identity-from-login-to-certificate-encryption) through a templated ACL, certificate signing and Transit encryption.
- [Check certificate revocation](project/labs/ldap-pki.md#pki-from-one-issuer-to-a-chain) with cert-manager in root and two child namespaces.
- [Resolve competing claims](project/labs/ldap-pki.md#when-two-resources-claim-one-openbao-path) when two connections point to one policy.

## Where it fits

The operator configures OpenBao. It does not sync secret values from OpenBao into Kubernetes
([ADR 0007: no OpenBao-to-Kubernetes secret sync](adr/0007-no-secret-sync.md)).

```mermaid
flowchart LR
  git["Git"] --> gitops["Argo CD or Flux"] --> crs["custom resources"]
  crs --> operator["openbao-config-operator"]
  operator -- "policies, auth roles, mounts" --> bao[("OpenBao")]
  delivery["secret delivery tool"] -- "reads secrets with that configuration" --> bao
  delivery --> pods["pods"]
```

- **Configuration as code.** Argo CD, Flux or `kubectl apply` put the custom resources in the cluster; the
  operator converges OpenBao to them. The [Argo CD](guides/argocd.md) and [Flux](guides/flux.md) guides deploy OpenBao, the operator and its configuration from Git end to end.
- **Secret delivery is a separate job.** Getting secret values into pods is done by tools such as External Secrets
  Operator or the Secrets Store CSI Driver. A typical split: the operator
  writes the policy and the Kubernetes auth role, and the delivery tool logs in with that role to read the secret.
- **Values written to Kubernetes.** Six kinds can write a value to a Kubernetes Secret they own, through
  `writeSecretRef`: the password a `RandomSecret` generates, and values OpenBao returns only once: an
  AppRole secret ID (`AppRoleSecretID`), OIDC client credentials (`OIDCClient`), a TOTP key URL and
  QR code (`TOTPKey`), and an exported private key (`PKIIssuer`, `PKIKey`).
