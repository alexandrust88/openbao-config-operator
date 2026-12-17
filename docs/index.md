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

## How a policy reaches OpenBao

The [quickstart](get-started/quickstart.md) grants one workload read access to a single
KV v2 secret. This is the complete [`ACLPolicy`](reference/api/sys-aclpolicy.md) from the demo.

```yaml title="examples/quickstart/policy.yaml"
--8<-- "examples/quickstart/policy.yaml"
```

| Manifest field | What happens in the demo |
| --- | --- |
| `spec.connectionRef.name` | The operator authenticates through the [`BaoConnection`](reference/api/core-baoconnection.md) called `openbao` in the `quickstart` Kubernetes namespace. |
| `spec.policy` | The operator writes the policy to OpenBao. The [`KubernetesAuthRole`](reference/api/auth-kubernetesauthrole.md) references it through `spec.policyRefs` so the `app` ServiceAccount receives it at login. |
| `spec.driftInterval` | The demo checks for changes every 30 seconds, subject to jitter. The [default for policies](reference/constants.md) is 15 minutes. |
| `spec.deletionPolicy` | The demo uses `Delete` for cleanup. If you omit this field, deleting the Kubernetes resource leaves the policy in OpenBao. |

After an edit, check [both status conditions](reference/status-and-events.md#observedgeneration).
`Ready` and `Synced` must be `True` for the policy’s current generation. To inspect the fields
available in your installed CRD, run this command against your cluster.

```bash
kubectl explain aclpolicies.spec --api-version=sys.obco.dev/v1alpha1
```

[Follow a reconciliation](architecture.md) · [Compare approaches](concepts/why.md) · [Architecture decisions](adr/README.md)

!!! note "Before using the operator in production"
    Check [compatibility](reference/compatibility.md), [known limitations](reference/limitations.md)
    and the [hardening guide](security/hardening.md). The API is `v1alpha1`. Fields can change
    in a minor release under the [deprecation policy](reference/compatibility.md#deprecation-policy).

## Operator behaviour

<div class="grid cards" markdown>

-   :material-code-braces:{ .lg .middle } **Typed OpenBao configuration**

    ---

    Look up a kind’s required fields, defaults and examples before writing a manifest.
    For other paths, [`BaoEndpoint`](reference/api/core-baoendpoint.md) accepts custom payloads. Disabling readback also disables drift detection.

    [:octicons-arrow-right-24: API reference](reference/api/index.md)

-   :material-account-lock:{ .lg .middle } **Tenant connections**

    ---

    A `BaoServer` defines the server address and TLS trust. A tenant connection selects
    the server, authentication method and base OpenBao namespace.

    [:octicons-arrow-right-24: Connections](reference/connections.md)

-   :material-volume-off:{ .lg .middle } **No writes in steady state**

    ---

    On a single OpenBao node with 5,000 settled objects, the load test recorded zero
    OpenBao writes and zero Kubernetes writes.

    [:octicons-arrow-right-24: Load testing](operate/load-testing.md#steady-state)

-   :material-timer-sync-outline:{ .lg .middle } **Scheduled drift checks**

    ---

    The operator periodically compares readable fields with the spec. You can set
    the interval per resource. Changes to write-only values in OpenBao are invisible.

    [:octicons-arrow-right-24: Constants and timings](reference/constants.md)

-   :material-import:{ .lg .middle } **Import existing configuration**

    ---

    `obc-import` reads a running OpenBao and writes custom resources in `Observe` mode. Review drift without changing OpenBao, then switch resources to `Manage` one at a time.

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

Use [Argo CD](guides/argocd.md), [Flux](guides/flux.md) or `kubectl apply` to deploy the
configuration. External Secrets Operator or the Secrets Store CSI Driver can then use the
configured auth role to retrieve application secrets.

Six kinds can also write generated or one-time values to a Kubernetes Secret they own
through `spec.writeSecretRef`. These include a generated password
([`RandomSecret`](reference/api/secrets-randomsecret.md)), an AppRole secret ID
([`AppRoleSecretID`](reference/api/auth-approlesecretid.md)), OIDC client credentials
([`OIDCClient`](reference/api/identity-oidcclient.md)), a TOTP key URL and QR code
([`TOTPKey`](reference/api/secrets-totpkey.md)), and an exported private key
([`PKIIssuer`](reference/api/secrets-pkiissuer.md), [`PKIKey`](reference/api/secrets-pkikey.md)).
