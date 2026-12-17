<p align="center"><img src="docs/assets/logo.svg" width="128" alt=""></p>

# OpenBao Config Operator

Declare [OpenBao](https://openbao.org) policies, auth roles, secrets engines and identities as
Kubernetes custom resources. Apply them with `kubectl`, Argo CD or Flux. The operator uses
each resource’s connection to reconcile an existing OpenBao server and reports the result in Kubernetes.

[![CI](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/ci.yml/badge.svg)](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/ci.yml)
[![Conformance](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/conformance.yml/badge.svg)](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/conformance.yml)
[![Release](https://img.shields.io/github/v/release/alexandrust88/openbao-config-operator?sort=semver)](https://github.com/alexandrust88/openbao-config-operator/releases)
[![Artifact Hub](https://img.shields.io/endpoint?url=https://artifacthub.io/badge/repository/openbao-config-operator)](https://artifacthub.io/packages/search?repo=openbao-config-operator)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-site-blue)](https://docs.obco.dev/)

[Quickstart](https://docs.obco.dev/get-started/quickstart/) · [Install](https://docs.obco.dev/get-started/install/) · [CRD reference](https://docs.obco.dev/reference/api/) · [Examples](https://docs.obco.dev/reference/examples/) · [Security model](docs/security.md)

Platform teams can delegate configuration changes without sharing an administrator token.
You deploy, initialise, unseal and upgrade OpenBao separately. To deliver existing secrets
to workloads, pair the operator with [External Secrets Operator](https://external-secrets.io).

> **API stability · `v1alpha1`**
> Fields can change in a minor release under the [deprecation policy](docs/reference/compatibility.md#deprecation-policy).
> Review the [risks](#risks) and [known limitations](docs/reference/limitations.md)
> before deploying to a shared server.

## Quick start

- **Try it on kind.** The [quickstart](https://docs.obco.dev/get-started/quickstart/) runs a disposable
  OpenBao dev server. Give a workload read access to a generated password, then change its policy
  in OpenBao and watch the operator restore the declared permissions.
- **Connect an existing server.** [Verify and install the release](https://docs.obco.dev/get-started/install/),
  [configure a tenant connection](https://docs.obco.dev/get-started/connect/) and
  [declare an ACL policy](docs/guides/policies.md).

These three quickstart manifests show how the operator’s login differs from the workload’s.
Open a resource name to see its fields, defaults and validation rules.

| Resource | What it controls | Manifest |
| --- | --- | --- |
| [`BaoConnection`](https://docs.obco.dev/reference/api/core-baoconnection/) | How the **operator** authenticates to configure OpenBao | [Operator login](examples/quickstart/openbaoconnection.yaml) |
| [`ACLPolicy`](https://docs.obco.dev/reference/api/sys-aclpolicy/) | Which paths a token can read, here just `quickstart-kv/data/app` | [Read policy](examples/quickstart/policy.yaml) |
| [`KubernetesAuthRole`](https://docs.obco.dev/reference/api/auth-kubernetesauthrole/) | Which **workload** can log in and receive that policy through `spec.policyRefs` | [Workload login](examples/quickstart/kubernetesauthrole.yaml) |

## What do you want to configure?

| Task | Start here |
|------|------------|
| Find the resource for an OpenBao API path | [Kind catalogue](docs/kinds.md) and [CRD reference](https://docs.obco.dev/reference/api/) |
| Reconcile OpenBao configuration from Git | [Argo CD](docs/guides/argocd.md) or [Flux](docs/guides/flux.md) |
| Give each tenant its own OpenBao namespace and connection | [Namespace boundaries](docs/guides/namespaces-and-tenants.md) and [two-tenant tutorial](docs/tutorials/tenant-onboarding.md) |
| Configure OIDC login, JWT roles and group mappings | [JWT and OIDC authentication](docs/guides/jwt-oidc-auth.md) |
| Adopt existing configuration without changing it during review | [Import and observe mode](docs/guides/import.md) |
| Investigate a failed update | [Status and events](docs/reference/status-and-events.md) and [troubleshooting](docs/operate/troubleshooting.md) |

## Explore the integration labs

[Choose a scenario](docs/tutorials/local-lab.md#choose-a-scenario) to run in GitHub Actions or on a disposable kind cluster.
Each profile starts from the source revision under test. Check the job log for the result on that revision.

| Question | Scenario |
| --- | --- |
| What if two resources manage the same OpenBao path? | [Competing policies](docs/project/labs/ldap-pki.md#when-two-resources-claim-one-openbao-path) test conflict, drift repair and adoption across two connections. |
| Which permissions survive a group change? | [Keycloak and ZITADEL](docs/project/labs/ldap-pki.md#large-oidc-groups-and-permission-changes) check fresh logins after membership or role changes. |
| Can a directory user sign a certificate and encrypt it? | [LDAP and FreeIPA](docs/project/labs/ldap-pki.md#follow-an-identity-from-login-to-certificate-encryption) combine identity templates, PKI and Transit in root and two child namespaces. |
| Can a tenant trust another tenant's certificate? | [cert-manager and OpenBao](docs/project/labs/ldap-pki.md#pki-from-one-issuer-to-a-chain) check independent issuers, renewal and revocation. |
| How does GitOps recover from drift? | [Argo CD](docs/how-to/argocd-lab.md) and [Flux](docs/how-to/flux-lab.md) deploy and reconcile configuration from Git. |

## Architecture

```mermaid
flowchart LR
  git["Git"] --> gitops["Argo CD or Flux"]
  gitops --> policy["ACLPolicy"]
  policy --> operator["OpenBao Config Operator"]
  policy -- "connectionRef" --> connection["BaoConnection"]
  connection -- "serverRef" --> server["BaoServer"]
  connection -. "identity" .-> operator
  server -. "address and TLS trust" .-> operator
  operator -- "read and reconcile" --> bao[("OpenBao")]
  operator -- "status" --> policy
```

The [reconciliation engine](docs/architecture.md) resolves the connection, checks ownership,
compares the desired configuration with OpenBao and reports the result in Kubernetes.
[Kind adapters](docs/adr/0002-generic-engine-with-adapters.md) define the API path, payload and comparison rules.

After changing a policy, check that [`Ready` and `Synced`](docs/reference/status-and-events.md#observedgeneration)
are both `True` for the current generation. A previous `Ready=True` can remain visible after a failed update.

## Security model

The platform team controls server addresses, trust roots, allowed tenant namespaces and token
audiences through [`BaoServer`](docs/reference/connections.md#baoserver).
A namespaced `BaoConnection` uses a local ServiceAccount for Kubernetes or JWT login, or a
local Secret for token or AppRole login. OpenBao ACLs limit what that identity can change.
See the [two-tenant isolation test](test/kind/isolation/chainsaw-test.yaml) and
[verification limits](docs/reference/limitations.md).

The default installation watches the whole cluster and needs access to Secrets.
For a shared cluster, limit `watchNamespaces` to the tenants the manager serves and
review their OpenBao policies. The [hardening guide](docs/security/hardening.md) covers
RBAC, network access and token handling.

The Helm chart runs the manager as a non-root user with a read-only root filesystem,
drops all Linux capabilities and uses the runtime's default seccomp profile.
See [how CI checks the chart](docs/security/ci-security.md#helm-security-checks)
and [how to enforce signed images](docs/security/release-admission.md).

## Supported resources and verification

[Browse the CRD schemas](https://docs.obco.dev/reference/api/) or find an OpenBao path in the
[kind catalogue](docs/kinds.md). The operator enables **75 built-in kinds** by default.
Another 52 experimental kinds require `--enable-plugin-kinds` and the corresponding plugins.

In the [OpenBao 2.7.2 API snapshot](docs/api-coverage.md), typed resources cover 107 of 115
configuration paths (93.0%). Including one-off actions, that is 107 of 352 writable paths
(30.4%). For the versions tested against a running server, see [compatibility](docs/reference/compatibility.md).

| Behaviour | How to verify it |
| --- | --- |
| Kubernetes checks manifests against OpenAPI schemas and CEL rules without an admission webhook. | [Validation design](docs/adr/0005-cel-validation-without-webhooks.md) |
| Existing objects require explicit adoption by default. Deleting a resource normally leaves its OpenBao object in place. Some deletes also require an annotation. | [Ownership and adoption](docs/concepts/index.md#ownership-and-adoption) and [destructive deletion](docs/adr/0013-destructive-delete-guard.md) |
| Default drift checks run every 15 minutes or one hour depending on the kind, with ±20% jitter. | [Intervals and request budgets](docs/reference/constants.md) |
| The single-node load test recorded zero OpenBao and Kubernetes writes with 5,000 settled objects. | [Test conditions](docs/operate/load-testing.md#conditions-of-these-numbers) and [measurements](docs/operate/load-testing.md#steady-state) |
| [`BaoEndpoint`](https://docs.obco.dev/reference/api/core-baoendpoint/) accepts custom payloads. Drift detection requires readback and only compares the supplied readable keys. | [Comparison limits](docs/reference/limitations.md#drift-detection-and-comparison) |
| Release assets include signatures, checksums, provenance and software bills of materials. | [Verify a release](docs/security/hardening.md#verify-the-release) and [inspect SBOMs](docs/maintainers/sbom-export.md) |

## Compatibility

Check the [OpenBao, Kubernetes and Helm version requirements](docs/reference/compatibility.md) before installation or upgrade.

## Risks

- **KV path recreation needs coordination.** Version-bounded cleanup preserves later writes, but administrators
  must not delete and recreate KV metadata while cleanup is running ([TD-008](docs/project/tech-debt.md#td-008-a-kv-history-purge-can-destroy-a-version-written-right-before-it)).
- **Write-only drift is invisible.** OpenBao never returns passwords and similar fields, so a change made to them
  outside Git is not detected ([known limitations](docs/reference/limitations.md#drift-detection-and-comparison)).
- **Hash-key rotation triggers writes.** Replacing the HMAC key used by `status.writeOnlyHash`
  rewrites each managed object with write-only inputs once ([known limitations](docs/reference/limitations.md#ownership-and-restore)).
- **Broad platform permissions can escalate.** The self-init identity denies edits to its own bootstrap objects,
  but policy-authoring and role-binding permissions still permit escalation. Split the identity ([RR-02](docs/security/threat-model.md#residual-risks-and-recommendations)).
- **One maintainer.** The project has a single maintainer today, and the bus-factor risk is stated in the
  governance ([GOVERNANCE.md](GOVERNANCE.md#single-maintainer-phase)).

## Choosing a configuration tool

Choose a tool around the workflow you want to maintain. [Why this operator exists](docs/concepts/why.md) explains the design trade-offs in more detail.

| Tool | Configuration model | Choose this when… |
|------|---------------------|-------------------|
| OpenBao Config Operator | Typed Kubernetes resources, tenant connections and reconciliation against OpenBao | You run OpenBao and want teams to manage configuration through Kubernetes and GitOps. |
| [Terraform Vault provider](https://github.com/hashicorp/terraform-provider-vault) | Terraform resources for the Vault API | Your team already manages configuration through Terraform plans, state and modules. |
| [redhat-cop vault-config-operator](https://github.com/redhat-cop/vault-config-operator) | Vault configuration CRDs authenticated through namespace-local ServiceAccounts | You run HashiCorp Vault and its supported kinds fit your existing Kubernetes workflow. |
| [Crossplane provider-vault](https://github.com/upbound/provider-vault) | Crossplane managed resources generated with Upjet for the Vault API | You already use Crossplane and want Vault configuration within that platform model. |
| [Bank-Vaults configurer](https://bank-vaults.dev/docs/concepts/external-configuration/) | External YAML or JSON configuration applied by the operator or CLI | You use Bank-Vaults and want its configuration workflow alongside its server tooling. |

The [local lab](docs/tutorials/local-lab.md) shows how to configure the OpenBao policies and auth roles
that External Secrets Operator uses to deliver secrets to Kubernetes.

## Documentation

- [CRD reference](https://docs.obco.dev/reference/api/), [manifest gallery](https://docs.obco.dev/reference/examples/) and [Helm values](docs/reference/helm-values.md)
- [Installation options](https://docs.obco.dev/operate/install-options/), [operations](docs/operate/) and [upgrade guide](https://docs.obco.dev/operate/upgrade/)
- [Threat model](docs/security/threat-model.md) and [hardening guide](docs/security/hardening.md)
- [Architecture](docs/architecture.md), [design decisions](docs/adr/), [verification](docs/project/verification.md) and [live testing](docs/operate/live-testing.md)
- [Roadmap](docs/maintainers/roadmap.md) and [release process](docs/maintainers/release-process.md)

## Community

- Questions and ideas: [GitHub Discussions](https://github.com/alexandrust88/openbao-config-operator/discussions).
- Bugs and kind requests: [issues](https://github.com/alexandrust88/openbao-config-operator/issues/new/choose).
- Security reports: privately, see [SECURITY.md](SECURITY.md).
- How the project is run: [GOVERNANCE.md](GOVERNANCE.md), [MAINTAINERS.md](MAINTAINERS.md),
  [code of conduct](CODE_OF_CONDUCT.md), [support](SUPPORT.md), [community guide](docs/community/README.md).

## Contributing

Contributions are welcome, from docs fixes to new kinds. Start with [CONTRIBUTING.md](CONTRIBUTING.md), then pick a
[good first issue](https://github.com/alexandrust88/openbao-config-operator/labels/good%20first%20issue)
or a **help wanted** item on the [roadmap](docs/maintainers/roadmap.md). Adding a kind follows a fixed recipe in
[AGENTS.md](AGENTS.md#adding-a-kind): types, an adapter, unit and integration tests, an example.

## License

Apache License 2.0. See [LICENSE](LICENSE).
