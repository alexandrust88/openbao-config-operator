---
description: "Find the decisions behind OpenBao Config Operator ownership, deletion, tenant isolation, reconciliation and API compatibility."
---

# Architecture decisions

Use these architecture decision records (ADRs) to understand why the operator behaves as it does.
For current manifests, start with the [kind catalogue](../kinds.md). For controller behaviour,
see the [reconciliation flow](../architecture.md) and [status reasons](../reference/status-and-events.md).

Earlier records retain the names used when the decisions were made.
[ADR 0025](0025-move-the-api-to-obco-dev.md) maps those names to the released API.
[ADR 0015](0015-create-and-orphan-by-default.md) defines the current creation and deletion defaults.

## Ownership and deletion

| Record | Decision |
| --- | --- |
| [0015 · Default policies](0015-create-and-orphan-by-default.md) | `Create` refuses an existing unowned object. `Orphan` leaves the OpenBao object in place when the Kubernetes resource is deleted. |
| [0012 · Competing claims](0012-ownership-path-index-and-marker.md) | A path index detects duplicate claims. Where OpenBao stores ownership markers, they take precedence. |
| [0013 · Destructive deletion](0013-destructive-delete-guard.md) | Deleting or recreating a guarded object requires explicit permission. Without it, a terminating Kubernetes namespace leaves that object in OpenBao. |
| [0024 · KV history cleanup](0024-bounded-kv-history-cleanup.md) | A persisted version cutoff protects concurrent writes during a history purge by `KVSecret` or `RandomSecret`. |
| [0016 · Import and observe](0016-observe-mode-and-import-tool.md) | `obc-import` emits resources in `Observe` mode so you can review drift before enabling writes. |
| [0019 · Pausing reconciliation](0019-pause-annotation.md) | Pause a single object, a Kubernetes namespace or a whole server. A paused deletion retains its finalizer. |
| [0004 · Original policy defaults](0004-creation-and-deletion-policy-defaults.md) | ADR 0015 replaces both defaults. The finalizer rule still applies to managed resources with `Delete`. |

## Tenant boundaries and credentials

| Record | Decision |
| --- | --- |
| [0003 · Connection scope](0003-connections-and-tenant-boundary.md) | A namespaced connection uses credentials from its own namespace. A cluster connection restricts the namespaces that can use it. |
| [0010 · Server trust](0010-openbaoserver-owns-address-and-audiences.md) | The platform owns the address, CA and allowed token audiences on `BaoServer`. This amends ADR 0003. |
| [0021 · Multiple clusters](0021-one-writer-cluster-per-namespace.md) | Assign one writer cluster per OpenBao namespace. Only kinds with server-side markers can detect another cluster’s claim. |
| [0007 · Secret delivery](0007-no-secret-sync.md) | Use a separate controller to project OpenBao secrets into Kubernetes. The operator can capture one-time outputs in a Secret. |
| [0017 · Rotated credentials](0017-write-once-fields-for-rotated-root-credentials.md) | Partly implemented. The engine supports a rotation nonce. Database root rotation currently uses create-only fields. |
| [0022 · Audit attribution](0022-audit-attribution-header.md) | The `X-Openbao-Config-Resource` header identifies the resource behind an OpenBao request. |

## Reconciliation and load

| Record | Decision |
| --- | --- |
| [0001 · OpenBao client](0001-openbao-api-client.md) | Adapters use logical paths through a shared client built on `github.com/openbao/openbao/api/v2`. |
| [0002 · Shared engine](0002-generic-engine-with-adapters.md) | Adapters describe how a kind maps to OpenBao. The engine handles reconciliation and lifecycle policies. |
| [0011 · Field comparison](0011-full-field-comparison.md) | Typed adapters compare declared defaults for omitted fields. This replaces the original comparison rule in ADR 0002. |
| [0014 · Drift checks](0014-drift-tiers-and-request-budget.md) | Two polling intervals and a shared per-server request limit keep drift reads from crowding out spec changes. |
| [0018 · Write budget](0018-write-circuit-breaker.md) | The engine limits background repairs per server. Creates, adoptions and changed inputs are exempt. |

## API design and compatibility

| Record | Decision |
| --- | --- |
| [0025 · Current API names](0025-move-the-api-to-obco-dev.md) | Release 1.0.0 moved API groups and annotations to `obco.dev` and shortened kind names. |
| [0009 · OpenBao support](0009-openbao-only-target.md) | The operator targets OpenBao. The [compatibility reference](../reference/compatibility.md) lists supported releases. |
| [0006 · Untyped endpoints](0006-endpoint-escape-hatch.md) | `BaoEndpoint` manages a path without a typed kind, subject to the same connection and lifecycle rules. |
| [0005 · Admission checks](0005-cel-validation-without-webhooks.md) | OpenAPI schemas and CEL rules validate resources without an admission webhook. |
| [0020 · CRD versions](0020-crd-versioning-without-webhooks.md) | The versioning policy applies when a second version is introduced. All CRDs currently serve `v1alpha1`. |
| [0023 · Upstream API changes](0023-openbao-api-changes-and-crd-lifecycle.md) | Partly implemented. Snapshot checks classify writable paths. Automated detection of field changes is still pending. |
| [0008 · Original API domain](0008-provisional-api-group-domain.md) | Superseded by ADR 0025. The [leader election Lease](../security/hardening.md#r-rbac-04-isolate-the-operator-namespace) still uses the original domain. |
