---
title: OpenBao Config Operator security model
description: Understand tenant identities, Kubernetes RBAC, OpenBao ACL boundaries, credential handling and release verification.
---

# Security model

The OpenBao Config Operator's security model: what it protects, from whom and how. It also covers
how to verify a release and how to [report a vulnerability](#report-a-vulnerability).

The full threat model, with data flows, trust boundaries, STRIDE threats per boundary and the
open gaps, is [threat model](security/threat-model.md). The deployment checklist that follows
from it is [hardening](security/hardening.md).

## Threat model

### Assets

| asset | where it lives |
|-------|----------------|
| OpenBao configuration: policies, auth roles, mounts, identities; together they decide who can read which secret | OpenBao, declared by custom resources |
| connection credentials: tokens, AppRole secret IDs, ServiceAccount tokens | Kubernetes Secrets, the TokenRequest API, files in the operator pod |
| secret inputs: passwords, JWTs, client secrets | Kubernetes Secrets referenced by `<field>SecretRef` |
| one-time outputs: secret IDs, OIDC client secrets, exported private keys | Kubernetes Secrets written through `writeSecretRef` |
| the hash key of `status.writeOnlyHash` | the hash-key Secret in the operator's Kubernetes namespace |

### Actors

| actor | can | cannot |
|-------|-----|--------|
| platform admin | create connections of both kinds, install the operator, write OpenBao policies | - |
| tenant (Kubernetes namespace admin or editor) | create and edit resources in its Kubernetes namespace through the `<release>-tenant-editor` role, aggregated into `admin` and `edit` | create or edit connections, write resource status, act with any OpenBao identity but the one of the connection in its Kubernetes namespace |
| compromised tenant | everything the tenant's OpenBao policy allows, inside the tenant's OpenBao namespace | reach the root or a sibling OpenBao namespace, borrow the operator's identity, read Secrets of other Kubernetes namespaces through the operator |
| compromised operator pod | everything its Kubernetes RBAC and every connection's OpenBao policy allow | - |

The OpenBao policy behind each connection identity is the real limit. The operator adds no
authority of its own on top of it.

## The tenant boundary

- A namespaced `BaoConnection` serves only resources in its own Kubernetes namespace.
- Its Kubernetes and JWT auth must name a `serviceAccountRef` in its own Kubernetes namespace. The
  CRD rejects a connection without one, and the manager repeats every admission check before it
  reads a credential, so a connection that bypassed validation fails with
  `serviceAccountRef is required for a namespaced connection`. The operator requests a 10-minute token for that ServiceAccount through the
  TokenRequest API and uses it for one login. A namespaced connection can never log in as the
  operator.
- `audiences` is required on those connections, so the token sent to OpenBao is never valid
  against the Kubernetes API server. Connections have no address: only the platform's
  `BaoServer` sets where the token goes, and it must be https unless `allowInsecureHTTP` is set.
- Injected identity and token files exist only on `ClusterBaoConnection`, which only platform
  admins create. `spec.allowedNamespaces` limits which Kubernetes namespaces may use it; without
  it, none can, and `{}` admits every Kubernetes namespace.
- The `<release>-tenant-editor` role grants every namespaced kind except `BaoConnection`, and
  only `get` on status subresources. Tenants therefore cannot choose an identity, and cannot forge
  `status.path` to steer a deletion.
- Secret references in a resource resolve in the resource's own Kubernetes namespace. A tenant
  cannot make the operator read a Secret in another Kubernetes namespace.
- `writeSecretRef` never takes over an existing Secret that the resource does not own: the
  operator fails with "the Secret exists and is not controlled by this resource".

See [ADR 0003](adr/0003-connections-and-tenant-boundary.md) for the decision.

### Follow a tenant request

For a namespaced connection using Kubernetes authentication, the path is:

```mermaid
flowchart LR
  resource["Tenant custom resource"] --> connection["BaoConnection in the same Kubernetes namespace"]
  connection --> request["TokenRequest for the tenant ServiceAccount"]
  request --> login["OpenBao Kubernetes auth role"]
  login --> policy["Scoped OpenBao ACL policy"]
  policy --> path["Managed path in the connection's OpenBao namespace"]
```

The operator orchestrates these requests, but the OpenBao token carries the connection identity's
permissions. Kubernetes RBAC decides who can edit the resource; the connection and server admission
rules decide which identity and server it can use; OpenBao ACLs decide which operations succeed.
A broad OpenBao policy remains broad even when the Kubernetes resource has a narrow name.

The [two-tenant tutorial](tutorials/tenant-onboarding.md) provides a concrete configuration to try.
Use [tenant-scoped operator policies](operate/openbao-policy.md#tenant-operator-in-a-child-namespace)
when granting configuration rights, and follow the [hardening checklist](security/hardening.md)
before sharing a deployment between teams.

## OpenBao namespace escape

A resource's `spec.openbaoNamespace` is relative to its connection's `openbaoNamespace`. Four checks keep it
inside:

1. The CRD pattern allows only segments that start with a letter, digit, `_` or `-`, separated by
   single slashes. A leading slash, an empty segment, `.` and `..` are rejected at admission. The
   connection's `openbaoNamespace` and `openbaoAuthNamespace` have the same pattern.
2. The engine rejects an OpenBao namespace with an empty, `.` or `..` segment, or a first segment `root`,
   with the reason `InvalidSpec`.
3. The client joins the relative OpenBao namespace to the base without resolving `.` or `..`. A `..`
   segment that reached it anyway becomes an invalid segment, which OpenBao refuses, so the
   request fails instead of climbing out of the base OpenBao namespace.
4. On deletion, the OpenBao namespace recorded in `status.openbaoNamespace` must lie inside the
   connection's current OpenBao namespace. Otherwise the operator refuses to delete and asks for
   `deletionPolicy: Orphan`.

`spec.openbaoNamespace` and `connectionRef` are immutable. If the connection's own `openbaoNamespace` changes
after a resource acquired its object, the resource stops with `NamespaceChanged` instead of
writing a second object elsewhere.

## Write-only inputs

OpenBao does not return passwords, JWTs and client secrets on read, so the operator cannot compare
them. It records `status.writeOnlyHash` instead and writes again when the hash changes.

The hash is an HMAC-SHA256 of the canonical JSON of the write-only values, keyed by a random
32-byte key in the hash-key Secret (`openbao-config-operator-hash-key` by default, set with
`--hash-key-secret`). Anyone who can read the status therefore cannot test guesses of a
low-entropy password offline. The manager creates the key when the Secret is absent, as an
immutable Secret. Protect it like any other Secret in the operator's Kubernetes namespace.

## Logs, events and status

- Logs never contain tokens, secret values or OpenBao response bodies.
- OpenBao errors keep only OpenBao's error strings, never a raw body. Write-only values that
  OpenBao echoes in an error message are replaced with `<redacted>` before the error reaches the
  status or the logs.
- `Updated` events name the keys that differed, never their values.
- Status holds paths, IDs, accessors and the HMAC, never secret values.
- The operator does not copy secret values from OpenBao into Kubernetes. It writes a Secret only
  for a value OpenBao returns once ([ADR 0007](adr/0007-no-secret-sync.md)).

## Environment isolation

- Run one operator installation per environment, and give each connection only the OpenBao it
  belongs to. A development cluster must not hold a connection to production OpenBao.
- Use a separate OpenBao identity, and policy, per connection. Do not share a token between
  connections or environments.
- Select only platform Kubernetes namespaces in a `ClusterBaoConnection`'s `allowedNamespaces`; never use `{}`.
- Secret values stay in OpenBao. Workloads read them with External Secrets Operator or an OpenBao
  agent, with their own identity, not through this operator.

## Kubernetes RBAC

| scope | grants | when |
|-------|--------|------|
| ClusterRole `<fullname>-manager` | `BaoServer` and `ClusterBaoConnection` with their status and finalizers; `get`, `list`, `watch` on Namespaces; `GET /.well-known/openid-configuration` | always |
| same ClusterRole | the namespaced kinds with their status and finalizers; Secrets (`get`, `list`, `watch`, `create`, `update`), ConfigMaps (read), `serviceaccounts/token` (`create`), Events | `watchNamespaces` empty |
| Role `<fullname>-manager` per listed Kubernetes namespace | the namespaced rules of the previous row | `watchNamespaces` set |
| Role `<fullname>-manager` in the release Kubernetes namespace | `get` on the hash-key Secret, `create` on Secrets | `watchNamespaces` set without the release Kubernetes namespace |
| Role `<fullname>-leader-election` | Leases and Events in the release Kubernetes namespace | `leaderElection.enabled` |
| ClusterRoles `<fullname>-metrics-auth`, `<fullname>-metrics-reader` | TokenReviews and SubjectAccessReviews for the metrics endpoint; `GET /metrics` for scrapers | `metrics.enabled` |

`create` on `serviceaccounts/token` lets the manager mint a token for any ServiceAccount in the
Kubernetes namespaces it covers. Set `watchNamespaces` to the Kubernetes namespaces that hold
connections and their references, so a compromised manager cannot impersonate ServiceAccounts elsewhere. The default install is
cluster-wide, which the threat model lists as residual risk
[RR-01](security/threat-model.md#residual-risks-and-recommendations).

By default the manager runs as UID 65532 in a distroless image with a read-only root
filesystem, all capabilities dropped, privilege escalation disabled and `RuntimeDefault`
seccomp. [Pod security settings](security/hardening.md#r-pod-02-keep-the-security-context)
cover platform-assigned IDs and local profiles.

The v1.0.0 chart enables automatic API token mounts on the manager ServiceAccount. The
development chart disables that default on accounts it creates. Both versions explicitly
mount the token in the manager Pod. Keep other workloads out of the operator namespace.
[OpenBao login](get-started/connect.md#log-in-as-the-operator) uses a separate audience.

The metrics endpoint requires an authenticated and authorised client. HTTP/2 is off by default on
the metrics server (`--enable-http2`).

## Supply chain

The [v1.0.0 release](https://github.com/alexandrust88/openbao-config-operator/releases/tag/v1.0.0)
includes a signed checksum manifest, build provenance and six software bills of materials
(SBOMs). The Helm chart and the Linux amd64 and arm64 images each have an SPDX and a
CycloneDX inventory. The chart pins the multi-platform image by digest.

### Verifying releases

1. [Verify the release](security/hardening.md#verify-the-release) with the expected repository,
   release workflow and tag. Cosign authenticates OCI artifacts and the checksum manifest.
   Helm verifies the packaged chart against its GPG provenance file.
2. Check the files you downloaded against the verified checksums.
3. [Enforce release identity at admission](security/release-admission.md) with Kyverno or
   Sigstore Policy Controller.

The development workflow also requires an authorised SSH signature on new release tags,
compares two independent image builds and signs per-platform vulnerability summaries.
The v1.0.0 Git tag was unsigned. Its published artifacts have their own signatures.

## Report a vulnerability

Do not open a public issue, pull request or discussion for a security problem. Report it privately
through GitHub's private vulnerability reporting: open the repository's **Security** tab and select
**Report a vulnerability**
(<https://github.com/alexandrust88/openbao-config-operator/security/advisories/new>). Include the
affected version or commit, the steps to reproduce and the impact you see.

The maintainers aim to acknowledge a report within 5 working days and to confirm or reject it, with
a CVSS severity, within 10 working days. Vulnerabilities in OpenBao itself go to the OpenBao
security team.

## Related

- [Threat model](security/threat-model.md)
- [Hardening](security/hardening.md)
- [Transit key policy](security/transit-key-policy.md)
