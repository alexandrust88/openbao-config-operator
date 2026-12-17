<p align="center"><img src="docs/assets/logo.svg" width="128" alt=""></p>

# OpenBao Config Operator

Manage OpenBao policies, auth methods, secrets engines and identity with Kubernetes custom
resources. Apply them with kubectl, Argo CD or Flux. The operator reconciles an existing
[OpenBao](https://openbao.org) server and reports drift in resource status.

[![CI](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/ci.yml/badge.svg)](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/ci.yml)
[![Conformance](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/conformance.yml/badge.svg)](https://github.com/alexandrust88/openbao-config-operator/actions/workflows/conformance.yml)
[![Release](https://img.shields.io/github/v/release/alexandrust88/openbao-config-operator?sort=semver)](https://github.com/alexandrust88/openbao-config-operator/releases)
[![Artifact Hub](https://img.shields.io/endpoint?url=https://artifacthub.io/badge/repository/openbao-config-operator)](https://artifacthub.io/packages/search?repo=openbao-config-operator)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-site-blue)](https://docs.obco.dev/)

[Quickstart](https://docs.obco.dev/get-started/quickstart/) · [Documentation](https://docs.obco.dev/) · [Supported resources](docs/kinds.md) · [Security model](docs/security.md) · [Releases](https://github.com/alexandrust88/openbao-config-operator/releases)

The operator manages configuration. You deploy, initialise, unseal and upgrade OpenBao
separately. For synchronising application secrets into Kubernetes, see
[External Secrets Operator](https://external-secrets.io).

> **API stability · `v1alpha1`**
> Fields can change in a minor release under the [deprecation policy](docs/reference/compatibility.md#deprecation-policy).
> Review the [risks](#risks) and [known limitations](docs/reference/limitations.md)
> before deploying to a shared server.

## Quick start

- **Try it locally.** Follow the [kind quickstart](https://docs.obco.dev/get-started/quickstart/) to grant a workload
  access to a generated password, then watch the operator repair a policy change. The demo uses a disposable
  OpenBao dev server. CI runs the same script with the chart and image built from the checkout.
- **Use an existing OpenBao server.** [Verify and install the release](https://docs.obco.dev/get-started/install/),
  then [configure a tenant connection](https://docs.obco.dev/get-started/connect/).

## What do you want to configure?

| Task | Start here |
|------|------------|
| Learn the workflow from installation to a Ready policy | [Quickstart on kind](https://docs.obco.dev/get-started/quickstart/) |
| Define and update an ACL policy | [Manage OpenBao policies](docs/guides/policies.md) |
| Reconcile OpenBao configuration from Git | [Argo CD](docs/guides/argocd.md), [Flux](docs/guides/flux.md) |
| Give each tenant its own OpenBao namespace and connection | [Namespaces and tenants](docs/guides/namespaces-and-tenants.md); to learn it on kind, [Onboard two tenants](docs/tutorials/tenant-onboarding.md) |
| Configure OIDC login, JWT roles and group mappings | [JWT and OIDC authentication](docs/guides/jwt-oidc-auth.md) |
| Adopt configuration already present in OpenBao | [Import and observe mode](docs/guides/import.md) |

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
  subgraph git["Git"]
    yaml["custom resources"]
  end
  subgraph k8s["Kubernetes"]
    gitops["Argo CD / Flux"]
    subgraph tenant["tenant namespace"]
      crs["ACLPolicy, KubernetesAuthRole, KVSecret, ..."]
      conn["BaoConnection"]
      sa["ServiceAccount"]
      sec["Secrets (inputs and one-time outputs)"]
    end
    server["BaoServer (cluster-scoped, platform-owned)"]
    subgraph op["openbao-config-operator"]
      engine["generic engine: ownership, drift tiers, write budget, conditions"]
      adapters["one adapter per kind: path, payload, field rules"]
      cache["one cached client per connection"]
    end
  end
  bao[("OpenBao")]
  yaml --> gitops --> crs
  crs --> engine
  engine --> adapters
  crs -- "connectionRef" --> conn
  engine --> cache
  conn --> cache
  server --> cache
  sa -. "TokenRequest" .-> cache
  sec -. "by reference" .-> engine
  cache -- "authenticate and call the OpenBao API" --> bao
```

The [reconciliation engine](docs/architecture.md) resolves the connection, checks ownership,
compares the desired configuration with OpenBao and reports the result in Kubernetes.
[Kind adapters](docs/adr/0002-generic-engine-with-adapters.md) define the API path, payload and comparison rules.
Check [both conditions](docs/reference/status-and-events.md#observedgeneration) against the current generation
before treating an update as applied.

## Security model

The platform team controls server addresses, trust roots and allowed tenant namespaces through `BaoServer`.
Each tenant connection authenticates with its own identity; OpenBao ACLs limit the configuration it can change.
Keep Secret references and ServiceAccounts in the tenant’s Kubernetes namespace. Resources default to leaving their OpenBao objects in place on
Kubernetes deletion, with an additional opt-in for destructive deletes.

The default installation watches the whole cluster and needs access to Secrets.
For a shared cluster, limit `watchNamespaces` to the tenants the manager serves and
review their OpenBao policies. The [hardening guide](docs/security/hardening.md) covers
RBAC, network access and token handling.

The Helm chart runs the manager as a non-root user with a read-only root filesystem,
drops all Linux capabilities and uses the runtime's default seccomp profile.
See [how CI checks the chart](docs/security/ci-security.md#helm-security-checks)
and [how to enforce signed images](docs/security/release-admission.md).

## Supported resources and verification

- **75 built-in kinds** (71 typed OpenBao kinds plus the server, two connection kinds and `BaoEndpoint`), with
  per-kind availability and test evidence in the [kind catalogue](docs/kinds.md). Built-in kinds cover 93.0%
  of configuration paths on OpenBao 2.7.2 (107 of 115; 30.4% of all 352 writable paths), classified per release in CI ([API coverage](docs/api-coverage.md)).
  52 further kinds are experimental and disabled by default behind `--enable-plugin-kinds`; check the catalogue
  for their paths and verification limits.
- **`BaoEndpoint` escape hatch** for every path without a typed kind, with the same drift, ownership and
  delete-guard rules ([ADR 0006](docs/adr/0006-endpoint-escape-hatch.md)).
- **Tenants act as themselves.** The platform team declares a cluster-scoped `BaoServer` (address, CA, allowed
  namespaces and token audiences). A namespaced [`BaoConnection`](docs/reference/connections.md)
  uses a local ServiceAccount for Kubernetes or JWT login, or a local Secret for token or AppRole login.
  The resulting OpenBao policies limit the tenant's access
  ([ADR 0003](docs/adr/0003-connections-and-tenant-boundary.md),
  [ADR 0010](docs/adr/0010-openbaoserver-owns-address-and-audiences.md)). The [e2e tests](test/kind) exercise
  tenant connections and a [two-tenant isolation test](test/kind/isolation/chainsaw-test.yaml); the
  [known limitations](docs/reference/limitations.md#verification) list what is not proven yet, and the default
  install is cluster-wide (RR-01 in the [threat model](docs/security/threat-model.md)).
- **Silent at rest.** A steady-state reconcile reads and never writes; `obco_writes_total` stays flat. The load
  test shows zero OpenBao and Kubernetes writes over three drift intervals at 5,000 objects
  ([load testing](docs/operate/load-testing.md#steady-state)).
- **Drift tiers.** Access-critical kinds (policies, auth) are checked every 15 minutes and everything else hourly,
  with ±20% jitter and a per-server request budget; per-object overrides ([ADR 0014](docs/adr/0014-drift-tiers-and-request-budget.md)).
- **Adopt a running server safely.** `obc-import` reads a live OpenBao and writes custom resources in `Observe`
  mode, which reports drift and never writes. Switch them to `Manage` one at a time ([import](docs/guides/import.md),
  [ADR 0016](docs/adr/0016-observe-mode-and-import-tool.md)).
- **Safe by default.** `creationPolicy: Create` and `deletionPolicy: Orphan` by default, one owner per path, a
  second guard before deleting mounts, namespaces, KV data, audit devices, key material, MFA methods, entities or
  the target of a `BaoEndpoint`, and a write circuit breaker
  ([ADR 0013](docs/adr/0013-destructive-delete-guard.md), [ADR 0018](docs/adr/0018-write-circuit-breaker.md)).
- **No webhooks, no cert-manager.** Validation is OpenAPI and CEL in the CRDs ([ADR 0005](docs/adr/0005-cel-validation-without-webhooks.md)).
- **Secrets only by reference.** Inputs come from Kubernetes Secrets; write-only values are tracked as an HMAC in
  status and never appear in status, events, logs or metrics.
- **Verifiable releases.** Verify the image and chart signatures, the signed checksum
  manifest and the provenance of each download using the
  [release verification guide](docs/security/hardening.md#verify-the-release).
  Each platform image and the Helm chart ship with SPDX and CycloneDX inventories.
  The [SBOM guide](docs/maintainers/sbom-export.md) covers rescanning and optional export
  to Dependency-Track or GUAC.

## Compatibility

Supported OpenBao, Kubernetes and Helm versions are listed in the [compatibility reference](docs/reference/compatibility.md).

## Risks

- **KV path recreation needs coordination.** Version-bounded cleanup preserves later writes, but administrators
  must not delete and recreate KV metadata while cleanup is running ([TD-008](docs/project/tech-debt.md#td-008-a-kv-history-purge-can-destroy-a-version-written-right-before-it)).
- **Write-only drift is invisible.** OpenBao never returns passwords and similar fields, so a change made to them
  outside Git is not detected ([known limitations](docs/reference/limitations.md#drift-detection-and-comparison)).
- **Hash-key rotation triggers writes.** Controlled key replacement is supported, but rewriting-free rotation is not.
  Replacing the key of `status.writeOnlyHash` rewrites every object with
  write-only inputs once ([known limitations](docs/reference/limitations.md#ownership-and-restore)).
- **Broad platform permissions can escalate.** The self-init identity denies edits to its own bootstrap objects,
  but policy-authoring and role-binding permissions still permit escalation; split the identity ([RR-02](docs/security/threat-model.md#residual-risks-and-recommendations)).
- **One maintainer.** The project has a single maintainer today, and the bus-factor risk is stated in the
  governance ([GOVERNANCE.md](GOVERNANCE.md#single-maintainer-phase)).

## Choosing a configuration tool

Choose a tool around the workflow you want to maintain. The links below point to each project's own documentation;
[Why this operator exists](docs/concepts/why.md) explains the design trade-offs in more detail.

| Tool | Configuration model | Choose this when… |
|------|---------------------|-------------------|
| OpenBao Config Operator | Typed Kubernetes resources, tenant connections and reconciliation against OpenBao | You run OpenBao and want teams to manage configuration through Kubernetes and GitOps. |
| [Terraform Vault provider](https://github.com/hashicorp/terraform-provider-vault) | Terraform resources for the Vault API | Your team already manages configuration through Terraform plans, state and modules. |
| [redhat-cop vault-config-operator](https://github.com/redhat-cop/vault-config-operator) | Vault configuration CRDs authenticated through namespace-local ServiceAccounts | You run HashiCorp Vault and its supported kinds fit your existing Kubernetes workflow. |
| [Crossplane provider-vault](https://github.com/upbound/provider-vault) | Crossplane managed resources generated with Upjet for the Vault API | You already use Crossplane and want Vault configuration within that platform model. |
| [Bank-Vaults configurer](https://bank-vaults.dev/docs/concepts/external-configuration/) | External YAML or JSON configuration applied by the operator or CLI | You use Bank-Vaults and want its configuration workflow alongside its server tooling. |

External Secrets Operator serves a complementary purpose: it delivers secret values to Kubernetes. This operator
can configure the OpenBao policies and auth roles that ESO uses; the [local lab](docs/tutorials/local-lab.md) tests
that integration.

## Documentation

The full documentation is published at
[docs.obco.dev](https://docs.obco.dev/).

| | |
|---|---|
| [Quickstart on kind](https://docs.obco.dev/get-started/quickstart/) | a local tutorial: OpenBao dev server, the operator and first resources |
| [Guides](docs/guides/) | auth methods, secrets engines, identity, the access model, tenants, Argo CD |
| [Install](https://docs.obco.dev/get-started/install/), [install options](https://docs.obco.dev/operate/install-options/) and [connections](docs/reference/connections.md) | install methods, CRDs, scope, tenancy models, HA, server and connection fields |
| [Kind catalogue](docs/kinds.md) | every kind, its path, availability and test evidence |
| [Import a running OpenBao](docs/guides/import.md) | `obc-import` and observe mode |
| [Operations](docs/operate/) | Argo CD health, backup and restore, runbooks, troubleshooting |
| [Upgrade](https://docs.obco.dev/operate/upgrade/) | API compatibility, CRD upgrades, rollback |
| [Security](docs/security.md), [threat model](docs/security/threat-model.md), [hardening](docs/security/hardening.md) | controls, residual risks, recommended settings |
| [Architecture](docs/architecture.md) and [ADRs](docs/adr/) | design rules and decisions |
| [Load testing](docs/operate/load-testing.md), [API coverage](docs/api-coverage.md), [verification](docs/project/verification.md) | the evidence behind the claims above |
| [Live kit lab](docs/operate/live-testing.md) | for contributors: a kustomize kit that applies every built-in kind to a running OpenBao, per connection mode |
| [Roadmap](docs/maintainers/roadmap.md) and [release process](docs/maintainers/release-process.md) | what comes next, versioning, support window, deprecation policy |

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
