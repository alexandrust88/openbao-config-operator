---
description: "Understand how OpenBao Config Operator reconciles Kubernetes resources, resolves credentials, detects drift and enforces ownership."
---

# Architecture

OpenBao Config Operator reconciles Kubernetes custom resources against an existing OpenBao
server. A platform team controls the server address and which Kubernetes namespaces may
use it. A tenant declares configuration through a connection whose OpenBao policies limit
what the operator can change.

```mermaid
flowchart TD
    git["GitOps controller or kubectl"] --> api["Kubernetes API and CRD validation"]
    api -->|watch| engine["Reconcile engine and kind adapter"]
    engine -->|connectionRef| resolver["Connection resolver"]
    resolver -->|serverRef| server["BaoServer and namespace rules"]
    resolver -->|credentials| pool["Authenticated client per connection"]
    engine -->|desired and observed state| pool
    pool -->|scoped requests| bao["OpenBao namespace and API path"]
    engine -->|conditions and status| api
```

For example, an `ACLPolicy` in Kubernetes namespace `payments` can use a
`BaoConnection` based in OpenBao namespace `team-a`. With
`spec.openbaoNamespace: staging` and `spec.name: reader`, the operator manages
`sys/policies/acl/reader` in `team-a/staging`. The Kubernetes namespace controls
which references are available. The [connection](#connections-and-the-tenant-boundary)
and the relative namespace determine where the request goes.

## Scope

Most managed resources describe one object at one API path. [Access models](#access-models)
can manage several objects, and [membership resources](#ownership) manage relationships.
The [kind catalogue](kinds.md) lists the typed APIs. [BaoEndpoint](#baoendpoint-the-escape-hatch)
handles configuration paths that lack a typed kind.

The operator does not deploy, initialise, unseal or upgrade the server. Applications
log in, request certificates and use encryption keys directly. For example, the
operator configures a PKI role and cert-manager uses it to obtain a certificate.
For ongoing delivery of secrets to applications, use a separate controller such as
External Secrets Operator ([ADR 0007](adr/0007-no-secret-sync.md)).

See [compatibility](reference/compatibility.md) for the OpenBao versions targeted by CI
and those verified on a running server, [constants and timings](reference/constants.md)
for defaults and [known limitations](reference/limitations.md) for gaps.

## Design rules

These rules describe the design contract. The numbers are stable because other pages cite them.
Rule 3 is not enforced yet, so it is listed under [Not yet enforced](#not-yet-enforced) and the list
below skips from 2 to 4.

- **1. A settled resource should need no OpenBao writes.** Watch for an increase in
  `obco_writes_total` while the spec, inputs and remote configuration are unchanged.
- **2. One cached client per connection.** The operator reuses the authenticated
  client and renews renewable tokens. [Client cache](#client-cache) explains when
  credential changes, token expiry and failed requests trigger another login.
- **4. One owner per managed path.** A second claim on the same server, OpenBao
  namespace and path reports `Conflict`, even through a different connection.
  [Ownership](#ownership) describes the exceptions for shared paths.
- **5. Create by default, adopt on request.** `creationPolicy` defaults to `Create`.
- **6. Retain by default.** `deletionPolicy` defaults to `Orphan`; `Delete` is opt-in and only then
  is a finalizer added. Destructive kinds need a second explicit guard, the annotation
  `obco.dev/allow-destructive-delete`: mounts, namespaces, KV data, audit devices, key material
  (`TransitKey`, `PKIIssuer`, `PKIKey`, `SSHCA`, `TOTPKey`), MFA methods, entities and `BaoEndpoint`. The
  human access of `AccessLayout` has its own guard, the annotation `obco.dev/allow-disruptive-update`.
- **7. Secrets by reference.** Supply sensitive values through Secret references.
  Keep them out of free-form fields such as `BaoEndpoint.spec.data`. Use
  `dataSecretRef` for sensitive payloads.
- **8. A tenant acts through its authorised connection.** A `BaoConnection` cannot
  select the operator's own credentials or supply a server address.
- **9. Use a scoped identity at runtime.** The [self-init example](guides/self-init.md)
  creates the operator's auth role and policy at first boot and revokes the transient
  root token. The operator also accepts static tokens. The administrator controls
  their privileges.
- **10. Check conditions for the current generation.** Managed kinds and `AccessLevel`
  report `Ready` and `Synced`. Servers and connections report `Ready` only. See
  [status and events](reference/status-and-events.md) and the [Argo CD](guides/argocd.md)
  and [Flux](guides/flux.md) health checks.

### Not yet enforced

- **3. The spec is the whole desired state.** The design calls for every typed field to
  participate in comparison and for removed fields to return to their defaults
  ([ADR 0011](adr/0011-full-field-comparison.md)). The [field inventory](project/labs/coverage-gaps.md)
  records evidence per field, but presence in a fixture or a reconciled resource
  cannot establish that the adapter sends, compares and resets it correctly.
  Some endpoints retain omitted values, including a pinned mount `plugin_version`.
  [Known limitations](reference/limitations.md) lists the exceptions.

## API groups

All groups are version `v1alpha1` under the API group domain `obco.dev`, which the project owns. All kinds except
`BaoServer` and `ClusterBaoConnection` are namespaced. Every kind is in the category `obco` and in the
category `obco-<group>`, so `kubectl get obco` lists them all and `kubectl get obco-sys` lists one group. The
most used kinds have `bao*` short names, such as `baopol` for `ACLPolicy`; use the full resource name, for
example `aclpolicies.sys.obco.dev`, in scripts.

| group | built-in kinds |
|-------|----------------|
| `core.obco.dev` | `BaoServer`, `BaoConnection`, `ClusterBaoConnection`, `BaoEndpoint` |
| `sys.obco.dev` | `ACLPolicy`, `PasswordPolicy`, `BaoNamespace`, `AuthMount`, `SecretsMount`, `Audit`, `AuditRequestHeader`, `RateLimitQuota`, `QuotaConfig`, `Plugin`, `CORSConfig`, `UIHeader`, `Logger`, `KeyRotationConfig`, `RaftAutopilot`, `BaoWorkflow` |
| `auth.obco.dev` | `KubernetesAuthConfig`, `KubernetesAuthRole`, `JWTAuthConfig`, `JWTAuthRole`, `JWTCELRole`, `AppRole`, `AppRoleSecretID`, `TokenRole`, `CertAuthConfig`, `CertAuthRole`, `CertAuthCRL`, `UserpassUser` |
| `secrets.obco.dev` | `KVSecret`, `KVConfig`, `KVSecretMetadata`, `RandomSecret`, `DatabaseConnection`, `DatabaseRole`, `DatabaseStaticRole`, `PKIIssuer`, `PKIKey`, `PKIRole`, `PKICELRole`, `PKIKeyConfig`, `PKIConfig`, `PKIACMEConfig`, `PKIAutoTidy`, `TransitKey`, `TransitCacheConfig`, `TransitKeyConfig`, `SSHCA`, `SSHRole`, `SSHZeroAddressConfig`, `KubernetesSecretsConfig`, `KubernetesSecretsRole`, `RabbitMQConfig`, `RabbitMQRole`, `TOTPKey` |
| `identity.obco.dev` | `IdentityEntity`, `IdentityEntityAlias`, `IdentityGroup`, `IdentityGroupAlias`, `IdentityGroupMembership`, `OIDCConfig`, `OIDCProvider`, `OIDCClient`, `OIDCKey`, `OIDCRole`, `OIDCScope`, `OIDCAssignment`, `MFAMethod`, `MFALoginEnforcement` |
| `access.obco.dev` | `AccessLevel`, `AccessGrant`, `AccessLayout` |

The six groups contain **75 built-in kinds**. The `auth` and `secrets` groups also
include **52 experimental plugin kinds**. The default Helm installation leaves
those CRDs and controllers disabled. See [plugin support](#plugin-support) for
the difference between enabling a controller and installing a server plugin.

Kinds are not prefixed, with three exceptions. The connection kinds, `BaoServer`, `BaoNamespace` and
`BaoEndpoint` take `Bao`, because their bare names would collide with core Kubernetes kinds. `ACLPolicy` and
`BaoWorkflow` avoid the plurals `policies` and `workflows`, which other operators use. The identity kinds take
OpenBao's `identity/` prefix (`IdentityEntity`, `IdentityGroup` and their aliases and memberships).

### Coverage policy

- The [API coverage report](api-coverage.md) classifies configuration separately
  from actions such as login, issuance and rotation. In the OpenBao 2.7.2 snapshot,
  107 of 115 configuration paths have typed kinds. The other eight use `BaoEndpoint`.
  The snapshot excludes external plugins.
- Some kinds deliver generated outputs to an owned Secret through
  `writeSecretRef`. [References](#references) explains recovery when delivery fails.

- **Root only:** nine sys kinds exist only in the root namespace and are refused elsewhere with
  `RootOnlyKind` (see [namespace scope](#namespace-scope)).
- **No generated types:** CRD types are written by hand with an explicit `Desired` per kind. The
  OpenBao OpenAPI spec has no enums, almost no `required` fields, no write-only or create-only
  markers, and duplicate operation IDs that overwrite schemas (`JwtWriteRoleRequest` holds the CEL
  role fields). A pinned OpenAPI snapshot still drives path-coverage checks.

## Components

The API packages have no dependencies on `internal/`, so other projects can import the types.
The [API reference](reference/api/index.md) documents the schema that Kubernetes validates.
The controllers below reconcile accepted resources against OpenBao.

### Layers

| layer | packages | owns | depends on |
|-------|----------|------|------------|
| API types | `api/common/v1alpha1`, `api/<group>/v1alpha1` | CRD schemas, defaults, CEL rules, condition and reason names | nothing in `internal/` |
| manager | `cmd/main.go`, `cmd/controllers.go` | flags, metrics and health servers, leader election, the hash key, the table of kind controllers | every layer below |
| connections | `internal/connection`, `internal/controller/core` | resolving a `connectionRef`, the tenant boundary, credential sources, `BaoServer` and connection status | engine contract, OpenBao client |
| OpenBao client | `internal/openbao` | HTTP, TLS, login and renewal, the per-connection client pool, the per-server rate limit, request metrics, the attribution header | OpenBao |
| engine | `internal/engine` | the reconcile sequence, ownership and path index, drift schedule, write budget, conditions, events, engine metrics | OpenBao client |
| adapters | `internal/controller/<group>` | per kind: path, desired payload, comparison rules, optional custom read, write, delete and status | engine contract, `internal/refs` |
| import | `internal/importer`, `cmd/obc-import` | reading a live server into resources with `managementPolicy: Observe` | adapters, engine, OpenBao client |

### Controllers

| controller | kinds | reconciler | name in metrics and logs |
|------------|-------|------------|--------------------------|
| server | `BaoServer` | `internal/controller/core/server_controller.go` | `baoserver` |
| connection | `BaoConnection`, `ClusterBaoConnection` | `internal/controller/core/connection_controller.go`, one per kind | `baoconnection`, `clusterbaoconnection` |
| access level | `AccessLevel` | `internal/controller/access/accesslevel.go`; writes nothing to OpenBao | `accesslevel.access.obco.dev` |
| engine | every other kind, one controller per kind; external-plugin kinds only with `--enable-plugin-kinds` | `engine.Reconciler` with the kind's adapter | `<kind>.<group>` in lower case, for example `aclpolicy.sys.obco.dev` |

A default install runs 75 controllers, one per built-in kind. Every controller runs only on the leader. Engine
controllers run `--max-concurrent-reconciles` workers each, or `--max-concurrent-reconciles-high-volume` for the
kinds that usually have many objects.

### Status ownership

| status | written by | when | read by |
|--------|------------|------|---------|
| `conditions`, `observedGeneration` of managed kinds | engine | at the end of every pass that changes them | Argo CD and Flux health checks, referrers (a referent must be `Ready` for its generation), `obco_resource_ready` |
| `path`, `openbaoNamespace`, `serverID` | engine | as a claim right before a create; again after a successful pass; cleared on `Conflict` and after a create that wrote nothing | the path index (one owner per path), deletion, the `NamespaceChanged` and `ServerChanged` checks |
| `acquired` | engine | once the object is created or adopted; cleared on `Conflict` | ownership checks, deletion (only an acquired object is deleted) |
| `writeOnlyHash`, `rotationNonce` | engine | after a successful write | the next pass, to decide whether write-only or write-once inputs must be sent again |
| `id` and kind-specific fields (`children`, `roles`, `managedKeys`, `latestVersion` and others) | the kind's adapter (`StatusWriter`, or the composite kinds' own bookkeeping), inside the engine's pass | after a successful sync or observe | referrers (`status.id`), the adapter's next pass and deletion |
| `citedBy` and conditions of `AccessLevel` | access level controller | on every change of a citing resource | its `obco.dev/in-use` finalizer |
| `BaoServer` status | server controller | after a probe that changed something | connection controller (a connection is `Ready` only when its server is) |
| connection status | connection controller | after a check that changed something | the resolver (resources wait while the connection is not `Ready` for its generation), `obco_connection_ready` |

No status is written by more than one controller. The exact fields and reasons are in
[status and events](reference/status-and-events.md).

## Connections and the tenant boundary

| kind | scope | owner | holds |
|------|-------|-------|-------|
| `BaoServer` | cluster | platform | `address`, CA bundle, `allowedNamespaces`, `allowedAudiences`, `rateLimit`, `requestTimeout` |
| `BaoConnection` | namespaced | platform, in the tenant namespace | `serverRef`, `openbaoNamespace`, `openbaoAuthNamespace`, `auth` |
| `ClusterBaoConnection` | cluster | platform | same, plus `allowedNamespaces`; may use the operator's own identity |

Resources reference a connection with `spec.connectionRef: {kind, name}`; `kind` defaults to
`BaoConnection`, which must be in the same namespace. Both fields are immutable (CEL). The fields,
credential sources and their CEL rules are in the [connections reference](reference/connections.md).

Credentials are read at each login, so rotation needs no restart. A namespaced connection logs in with a
ServiceAccount token from TokenRequest, or a token or AppRole from a Secret in its own namespace. Only the
cluster kind may use the operator pod's own projected token (`injectedIdentity`) or a token file, because only
platform admins create it; that right is as strong as the operator's own OpenBao identity.

The following checks apply to namespaced connections
([ADR 0003](adr/0003-connections-and-tenant-boundary.md)).

- **Destination.** The connection has no address field. Its `serverRef` must name
  a `BaoServer` whose `allowedNamespaces` selects the tenant's namespace. If the
  server is missing, the connection reports `ServerNotReady` and dependent
  resources report `ConnectionNotReady`. If the namespace selector excludes the
  tenant, the connection reports `ConnectionDenied`.
- **Identity.** A `BaoConnection` cannot use `injectedIdentity` or `filesystem`.
  For Kubernetes and JWT logins, both CEL and the resolver require
  `serviceAccountRef` and `audiences`.
- **Token audience.** Before a TokenRequest, the operator requires each audience
  to appear in the server's `allowedAudiences` and rejects known API server
  audiences. These include the built-in Kubernetes defaults, the discovered
  ServiceAccount issuer and values configured with `--apiserver-audiences`.
- **OpenBao access.** OpenBao enforces the policies of the authenticated identity.
  Grant the connection only the permissions its tenants need. Anyone who can
  declare resources using that connection can exercise those permissions
  through the supported resource types.

Remaining verification gaps are in the [known limitations](reference/limitations.md#verification). The default install also holds
cluster-wide Secret and TokenRequest rights ([security model](#security-model), RR-01).

`BaoServer` status reports `Ready`, `version`, `sealed` and `standby` from the unauthenticated
`sys/seal-status` and `sys/health` in the root namespace. Connection status copies those and adds
`authenticated`, checked with `auth/token/lookup-self`; a connection is `Ready` only when its server
is. Both statuses are written only when they change.

### Namespace scope

A resource's effective OpenBao namespace is the connection's `openbaoNamespace` joined with its own
`spec.openbaoNamespace`, which is relative and cannot climb out: CEL rejects a leading `/` and `.`/`..`
segments, and the engine (`openbao.ValidateNamespace`) refuses them again with `InvalidSpec`. Two
login locations are common. The login namespace selects the auth mount. It does
not widen the connection's target namespace.

| `openbaoNamespace` | `openbaoAuthNamespace` | Login namespace | Possible targets, subject to OpenBao policy |
|---|---|---|---|
| unset | unset | root | root and descendants |
| `team-a` | `""` | root | `team-a` and descendants |
| `team-a` | unset | `team-a` | `team-a` and descendants |

The root-only kinds are `Audit`, `AuditRequestHeader`,
`RateLimitQuota`, `QuotaConfig`, `Plugin`, `CORSConfig`, `UIHeader`, `Logger` and `RaftAutopilot`.
OpenBao 2.7.2 answers 400 ("operation only available in root namespace", "operation unavailable in
namespaces") or 404 (plugin catalog) for them in a child. Their adapters implement `engine.RootOnly`,
and the engine stops such a resource whose effective namespace is not the root with `Ready=False`
reason `RootOnlyKind`, before reading or writing its target path. `KeyRotationConfig` needs the root or a sealable
namespace and reports `Unsupported` elsewhere.

### Client cache

`internal/openbao` keeps one authenticated client per connection, keyed by connection UID,
connection generation, server generation and a hash of the credential inputs. The credential inputs are the
content of the referenced credential Secret and CA object, not their `resourceVersion`, so an edit that changes
only labels or annotations does not force a new login; a token file is keyed on its modification time. A changed
value logs in again and revokes the token of the replaced login. Each client:

- renews a renewable token once a third of its TTL has passed and logs in again before a
  non-renewable token expires;
- on a 401 logs in again and retries the request once;
- on a 403 calls `auth/token/lookup-self`: when the token is still valid, the 403 is a policy denial and the
  request fails with `PermissionDenied` without a login; when lookup-self fails, it logs in again and retries
  once;
- logs in again after a 401 or a failed lookup-self at most once per 5 s, so a dead credential cannot cause a
  login storm;
- retries 429 and 5xx with backoff, inside one token bucket per server shared by every connection
  to it (`BaoServer.spec.rateLimit`); every HTTP attempt takes a token, retries, logins and token
  renewals included; drift reads go without priority, so spec changes go first;
- never follows a redirect;
- serves another OpenBao namespace from a clone (`WithNamespace`) without changing the shared
  client;
- shares one login between concurrent cache misses; the login runs detached from any single
  caller's context (with its own timeout), and each caller stops waiting when its own context ends;
- revokes the token it logged in for, best effort and in the background, when the connection is
  deleted, denied or its credentials change; a static token (`auth.token`) is never revoked.

The renewal points, the re-login floor and the retry counts are in
[constants and timings](reference/constants.md#login-renewal-and-tokens).

## Resources

### Common spec

Kinds managed by the generic engine embed `common.ResourceSpec` inline. The server, connections and `AccessLevel` have their own schemas.

| field | default | meaning |
|-------|---------|---------|
| `connectionRef` | required | which connection to use; immutable |
| `openbaoNamespace` | `""` | OpenBao namespace relative to the connection's OpenBao namespace; immutable |
| `creationPolicy` | `Create` | `Create`: refuse an existing object it does not own. `Adopt`: manage only an existing object. `CreateOrAdopt`: either |
| `deletionPolicy` | `Orphan` | `Orphan`: leave the object. `Delete`: remove it on CR delete |
| `driftDetection` | `Enabled` | `Disabled`: never re-read on a schedule; a pass runs on a spec, Secret or referent change, and once after an operator restart |
| `driftInterval` | tier default | per-object drift interval, at least 30 s |
| `managementPolicy` | `Manage` | `Observe`: read and report drift, never write or delete (see [operational safety](#operational-safety)) |

Some kinds only permit `Orphan`. Their CRDs reject `Delete` at admission.
Settings that already exist with defaults, such as `KVConfig` and `PKIConfig`, implement
`Singleton`. The engine adopts an existing singleton under any creation policy.
Where supported, deleting such a setting can reset it to defaults.
Consult the [kind catalogue](kinds.md) before choosing a deletion policy.

### Common status

The corresponding `common.ResourceStatus` includes the conditions `Ready` and `Synced`, `observedGeneration`, the full
OpenBao `path`, the absolute `openbaoNamespace`, the `serverID` the object was acquired on, `acquired`, `writeOnlyHash`,
`id` and `rotationNonce`. Each field is defined in
[status and events](reference/status-and-events.md#common-to-every-managed-kind); the rules below are why they
exist.

Under `managementPolicy: Observe`, the path index excludes the resource.
The engine leaves existing acquisition data in status. Switching back to `Manage`
makes those recorded paths visible to the index again. A resource with no recorded
path can still store the `serverID` associated with an observed `id` so referrers
can check its origin.

The index, create lock and request use a canonical path. Leading and trailing slashes
are dropped, so `sys/policies/acl/foo/` and `sys/policies/acl/foo` identify the same object.

The engine considers a resource settled when all three checks pass.

- `Ready` and `Synced` are both `True` for the current generation.
- The resource has acquired the object or is in observe mode.
- The write-only hash, rotation nonce and server ID match status.

With `driftDetection: Disabled`, a settled resource can skip the remote read only
if the rendered payload matches the last successful pass in this process.
Changing the payload or restarting the process forces a read. Editing a label
on a referenced Secret can leave the payload unchanged. Adapters that
refresh output Secrets, such as `OIDCClient` and `RandomSecret`, still check their
outputs on reconcile events.

### The engine

`internal/engine` holds one generic reconciler ([ADR 0002](adr/0002-generic-engine-with-adapters.md)).
Each kind supplies an `Adapter` (`internal/engine/contract.go`):

```go
type Adapter[T Object] interface {
    Path(obj T) string                                               // relative to the object's OpenBao namespace
    Desired(ctx context.Context, r Resolver, obj T) (Payload, error) // may resolve Secret and cross-resource refs
    Fields() FieldSpec                                               // comparison rules
}
```

Kinds that do not fit "write a payload to a path" implement optional interfaces. The engine checks for each one
with a type assertion, so a kind pays only for what it uses.

| interface | the adapter |
|-----------|-------------|
| `FieldsProvider` | adds per-object comparison rules, merged over `Fields()` |
| `PathResolver` | computes the path from a referenced object, such as a mount chosen by `mountRef` |
| `Observer` | replaces the default read, for example a lookup by name or a list and filter |
| `Writer` | replaces the default write, for example enable then tune a mount; returns `ErrNothingWritten` when the server already caught up |
| `Deleter` | replaces the default delete of `status.path` |
| `StatusWriter` | copies server-side values (ids, accessors) into the status after a successful sync |
| `OutputWriter` | turns a write response into an owned Kubernetes Secret, for values OpenBao returns once |
| `OutputSecretNamer` | names that Secret, so the engine refuses a Secret it does not own before anything is written to OpenBao |
| `OutputRefresher` | rebuilds the output from a read, for outputs OpenBao can return again, so a lost Secret is rewritten without an OpenBao write |
| `OutputsDeliveredHook` | cleans up in OpenBao once the output Secret holds the current value, such as destroying replaced secret IDs |
| `Destructive` | marks a kind whose delete destroys data; `Delete` and a recreate need the destructive annotation |
| `DriftTier` | puts the kind in the access-critical drift tier |
| `Marker` | writes and reads the server-side ownership marker where the object has metadata |
| `RotationNonce` | supplies the nonce that re-sends `WriteOnce` fields |
| `ReadBackSkipper` | skips the read after a write for objects that cannot be read back |
| `SharedPath` | writes to a path another resource owns on purpose (`IdentityGroupMembership`, claim-only edge kinds); left out of the path index and the marker |
| `Singleton` | marks configuration that always exists with defaults; adopted whatever the `creationPolicy` |
| `RootOnly` (`rootonly.go`) | refuses a child namespace with `RootOnlyKind` before reading or writing its target path |
| `ReferenceWatcher` (`references.go`) | names the referenced kinds, which the engine watches to re-queue referrers |
| `SecretReferencer` (`secretindex.go`) | names the Secrets the resource reads, for the metadata-only Secret watch |

`ChildOwner` (`ownership.go`) is implemented by the composite resource types, not by adapters: it adds the paths
of the children they created to the path index. On the connection side, `CleanupConnections`, `ServerResolver`
and `ClusterIdentifier` let the engine delete through a terminating connection, key the path index, the write
budget and pause by server, and bind objects to a cluster id.

Adapter errors map to reasons: `ErrInvalidSpec` is terminal (`InvalidSpec`, no retry until the
spec or a Secret changes), `ErrUnsupported` and `ErrPluginNotRegistered` retry at the drift interval,
`ErrInProgress` requeues without backoff, `ErrConflict` reports `Conflict` and `ErrReferenceNotReady` stalls with
a growing retry. Write errors redact any write-only value OpenBao echoes.

### Field classes

The comparison in `internal/engine/compare.go` treats each key by its class
([ADR 0011](adr/0011-full-field-comparison.md)):

| class | `FieldSpec` | compared | sent |
|-------|-------------|----------|------|
| normal | (default) | as JSON, so numbers compare numerically; nested maps exactly, so a nested key removed from the spec is a difference | yes |
| partial | `Partial` | nested maps on the desired keys only, for maps the server merges into or extends; a trailing `*` matches by prefix | yes |
| duration | `Durations` | in seconds, so `"1h"` equals `3600`; only for keys listed, which is opt-in per adapter | yes |
| set | `Sets` | order and duplicates ignored | yes |
| alias | `Aliases` | the read name mapped to the write name, for example `token_period` to `period`; when a read holds both names the read name wins | yes |
| write-only | `WriteOnly` | no; HMAC into `writeOnlyHash` | yes, every write, because several config endpoints replace the whole object |
| write-once | `WriteOnce` + `RotationNonce` | no | on create, and again only after a rotation nonce changes ([ADR 0017](adr/0017-write-once-fields-for-rotated-root-credentials.md)) |
| create-only | `CreateOnly` | no | on create only; on a destructive kind a changed value recreates the object, behind the guard |
| server-owned | `ServerOwned` | no | no (accessor, `creation_time`) |

A nil value, an absent key, an empty list and an empty map are equal to one another; `""`, `0` and `false` are
not equal to absent. Only the keys `Desired` returns are compared, which is why rule 3 depends on each adapter
returning every typed field ([not yet enforced](#not-yet-enforced)). `BaoEndpoint` compares only its data keys,
so a key removed from `data` is not unset on the server.

### Reconcile sequence

`engine.Reconciler.Reconcile` (`internal/engine/reconciler.go`) runs these steps in order; any step can end the
pass with a condition and a requeue:

1. **Pause.** The `obco.dev/paused` annotation on the resource, its Kubernetes namespace or its
   `BaoServer` stops the pass with `Paused`: no read, write or delete.
2. **Deletion.** A resource being deleted goes to [deletion](#deletion) instead.
3. **Connect.** Resolve the connection (`ConnectionNotReady`, `ConnectionDenied`), validate `spec.openbaoNamespace`
   (`InvalidSpec`), refuse a root-only kind in a child namespace (`RootOnlyKind`), compare the recorded namespace
   (`NamespaceChanged`), resolve the server and its cluster id, and compare the recorded `serverID`
   (`ServerChanged`).
4. **Recovery ramp.** The first pass after `ConnectionNotReady` waits for the server's recovery ramp, so the
   backlog after an outage reaches the server gradually.
5. **Finalizer.** Add the finalizer when the effective policy is `Delete` (and not `Observe`), or remove it.
6. **Desired.** Build the payload and comparison rules. Resolve Secrets and referents.
   In manage mode, add an ownership marker where supported.
7. **Hash.** Compute `writeOnlyHash` in manage mode and check the rotation nonce.
8. **Settled.** Apply the [settled checks](#common-status) before skipping a read.
9. **Path index.** Resolve and validate the path. For exclusive managed paths, an
   older resource that owns the same path on this server causes `Conflict`.
10. **Read.** A 404 means absent; a 404 "namespace not found" and a missing referent stall with
    `ReferenceNotReady`. A 403 is `PermissionDenied`. The default reader treats HTTP 400 as
    an error. Individual adapters recognise specific absence responses such as
    `no such CRL` for `CertAuthCRL`. Under `Observe` the pass
    reports `Observed`, `Drifted` or `NotFound` here and stops.
11. **Create lock.** Before a create, take the per-server, per-path lock and read again, so of two resources
    only the first creates.
12. **Live owner check.** Before a create or an adoption, read the claims on the path from the API server
    rather than the cache, so a resource never adopts what an older resource has just created.
13. **Marker and acquire.** A marker from another cluster is `Conflict`; a marker naming this resource is
    ours; otherwise apply `creationPolicy` (`Conflict` or `NotFound`, `Adopted` event on adoption).
14. **Destructive guard.** A changed create-only field on a destructive kind needs the destructive annotation
    (`DeleteGuarded`).
15. **Cluster id re-check.** Before a create or a recreate, read the cluster id again past the client's cache; a
    different server means `ServerChanged`. A permitted recreate then deletes the object.
16. **Write.** Compare by field class and hash. When a write is due, refuse an output Secret this resource does
    not own (`SecretNotOwned`); then a rewrite of an owned object with an unchanged spec and unchanged inputs
    takes a slot of the server's write budget, or waits with `WriteBudgetExceeded`; then claim the path in status
    before a create, write, and record `acquired: Created` at once after a create. A 404 "no handler for route"
    on a write is `ReferenceNotReady` (the mount does not exist yet).
17. **Outputs.** Write one-time outputs to the owned Secret, or refresh them from the read.
18. **Read-back.** Read the object again and compare; a mismatch gives `OutOfSync` and a backoff retry.
19. **Status.** Let the `StatusWriter` copy server values, record path, namespace, server, hash and
    `observedGeneration`, set `Ready` and `Synced`, write the status only if it changed, and requeue at the
    jittered drift interval.

The finalizer is added in step 5, before the path index check in step 9, so a resource that ends in `Conflict`
can still hold a finalizer; deletion then removes it without touching the object, because only an acquired path
is deleted.

### Ownership

The ownership key combines the **OpenBao server, effective namespace and canonical
path**. Changing the Kubernetes object name or using another connection to the same
server does not give a second writer a separate target. The engine checks other
claims, the recorded path and server, and any remote marker
([ADR 0012](adr/0012-ownership-path-index-and-marker.md)).
`IdentityEntity`, `IdentityGroup`, `BaoNamespace` and `KVSecretMetadata` store a
managed-by marker, cluster ID and resource UID in OpenBao metadata.

Two adapters deliberately share paths. `IdentityGroupMembership` tracks the members
it adds to an existing group. Deleting a membership with `deletionPolicy: Delete`
removes those members while leaving the group in place. `AppRoleSecretID` manages
an individual secret ID through the role's shared generation endpoint.

The path index is a field index on the absolute OpenBao path only. Claims on another server are filtered out
afterwards, by the recorded `serverID` or, before one is recorded, by the server behind the claimant's
connection; a claimant whose server cannot be resolved keeps its claim. Among claims on one server, the oldest
`creationTimestamp` keeps the path. Timestamps have a resolution of one second, so on a tie a resource that
already holds the path wins over one that does not, and kind, namespace and name decide the rest.

An existing object that passes neither the marker nor the status check: `Create` reports `Conflict`; `Adopt` and
`CreateOrAdopt` take it over, and so does a `Singleton` kind under any policy. After status loss, kinds without a
marker need a one-time `Adopt`. The children that `AccessGrant` and `AccessLayout` created are in the path index
too, and a planned child that another resource owns is never written, whatever the `creationPolicy`: before
acquisition the resource reports `Conflict`, afterwards a reconcile error that keeps its own claim.

Before a create the engine records the path and server in the status (a claim) and the path index
shows it to every other resource; within the operator, creates of one path on one server run one at
a time and read the object again first, so of two `Create` resources only the first creates it and
the second gets `Conflict`. The live claim check before a create or an adoption reads only in the watched
namespaces (`--watch-namespaces`) and does not list every resource of the kind for each object. A create that
wrote nothing leaves no claim unless the object exists afterwards, so a failed create never lets the resource
take over an object somebody else creates later. Once a create succeeded, `acquired: Created` is recorded at
once, before outputs are delivered, so a later error in the same pass (an undelivered one-time output, a create
that takes several steps) leaves the object owned and deletable. Kinds created by a POST to a collection
(aliases, MFA methods) make no claim.

Acquisition is bound to the server: `status.serverID` holds the server's cluster id, which
`sys/health` reports without a token and which survives restarts. Each client caches it briefly and reads it
again, past the cache, right before a create, a recreate and a delete, so a
different server behind the same address (a DNS or load balancer change, a re-initialised server)
gets none of them. If a connection or `BaoServer` change makes the resource reach another
cluster, reconciling stops with `ServerChanged` and nothing is written or deleted there. This holds
under `managementPolicy: Observe` too: Observe never rebinds a recorded `serverID` while the
resource holds a path, so switching to Observe and back cannot take over the other server's
object. To move a resource to the new server on
purpose, release it: clear its status (`kubectl patch <kind> <name> --subresource=status --type=merge
-p '{"status":null}'`); the next reconcile treats the new server like a first apply, so set
`creationPolicy: Adopt` or `CreateOrAdopt` if the object already exists there.

### Deletion

- `Orphan` (default): no finalizer, nothing removed.
- `Delete`: finalizer; the engine deletes `status.path`. A 404 counts as success, and a child whose
  parent mount or namespace is gone counts as deleted. If the connection or a credential is gone,
  the finalizer stays with `Synced=False` reason `CleanupBlocked` and the engine retries.
- A terminating Kubernetes namespace leaves the object behind in two cases, because holding the finalizer would
  block the Namespace forever: the connection is not ready, or the kind is destructive and the resource lacks
  the destructive annotation. The engine then removes the finalizer, leaves the object in OpenBao and records a
  Warning event with reason `Orphaned`.
- Before deleting, the engine reads the cluster id again, past the client's cache, to check that the
  connection still reaches the server in `status.serverID` and, for kinds with an ownership marker, re-reads the
  object: another server (`ServerChanged`) or a marker naming another cluster or resource (`Conflict`) leaves the
  object in OpenBao, removes the finalizer and records a Warning event. The same applies when an older
  resource owns the path.
- [Destructive kinds](kinds.md) delete only with the annotation `obco.dev/allow-destructive-delete: "true"`;
  otherwise, in a live Namespace, the finalizer holds with reason `DeleteGuarded`. The same annotation gates an
  update that would recreate the object ([ADR 0013](adr/0013-destructive-delete-guard.md)).
- `KVSecret` and `RandomSecret` retain KV v2 metadata. For an operator-created path with destructive
  deletion allowed, the adapter checkpoints `status.purgeThroughVersion`, then destroys only versions
  up to that bound in batches of 64; retries never widen it ([ADR 0024](adr/0024-bounded-kv-history-cleanup.md)).
- Deleting `KVSecretMetadata` with `Delete` and the destructive annotation removes
  the metadata **and all versions**. The bounded cleanup above applies only to
  `KVSecret` and `RandomSecret`.
- `AccessLayout` keeps its human-access guard; `AccessLevel` cannot be deleted while cited.

### References

- Secret inputs use `<field>SecretRef: {name, key}` in the same namespace. A metadata-only Secret
  watch with a field index re-queues only the resources that use a rotated Secret; Secret values
  are read live and never cached.
- Cross-resource references are flexible (`internal/refs`): exactly one of a literal OpenBao value
  (`entityID`, `mountAccessor`), an OpenBao name or path resolved through the connection
  (`entityName`, `mountPath`), a same-namespace Kubernetes object (`entityRef`, `mountRef`) or a
  label selector over such objects (`entitySelector`, `mountSelector`). CEL enforces exactly one.
  Kubernetes referents must be `Ready` for their current generation, provide the value in
  `status.id`, and have been reconciled on the referrer's server (`status.serverID`) and OpenBao
  namespace. The resolver rejects terminating objects and current sync failures. A paused
  object or an observed object reporting drift can still supply an otherwise valid ID.
- The engine indexes Kubernetes references by kind and name. A selector watches changes to
  any object of its target kind in the same Kubernetes namespace. These watches cover
  `ACLPolicy`, `AuthMount`, `SecretsMount`, `AccessGrant`, both identity alias kinds,
  `IdentityGroupMembership`, `MFALoginEnforcement`, `OIDCAssignment` and `OIDCProvider`.
  Both `AccessGrant` and `AccessLayout` also watch the `AccessLevel` they cite.
  OpenBao names and paths are resolved again during reconciliation.
- `ACLPolicy.spec.accessorRefs` resolves named auth mounts. In the
  [templated policy example](guides/templated-policies.md), the adapter substitutes
  the current mount accessor for `${accessor:kubernetes}`. OpenBao evaluates the
  remaining identity expression when the workload uses its token.
- For `KubernetesAuthConfig` and `KubernetesSecretsConfig`, changing a ConfigMap or Secret
  referenced by `kubernetesCACertFrom` queues the dependent resources. The operator reads
  the selected key and validates the PEM certificate bundle before sending it to OpenBao.
- One-time outputs use `writeSecretRef: {name}`. The operator writes the Secret only if it is
  absent or already owned by the CR, and sets the CR as owner; it refuses any other Secret.
  Every `OutputWriter` adapter also implements `OutputSecretNamer`, so that refusal comes before
  anything is generated in OpenBao.
- The engine watches the output Secrets it owns (`Owns`, metadata only), so a deleted or edited Secret
  re-queues its resource.
- A Secret write can still fail after OpenBao generated the value. The value is never kept in
  status or memory, so delivery is modelled per kind:

  | kind | value readable again | after a failed Secret write |
  |------|----------------------|-----------------------------|
  | `RandomSecret`, `OIDCClient` | yes, from KV or the client read | the next pass writes the Secret again (`OutputRefresher`), with no OpenBao write and no reported drift; `Ready=False` reason `OutputNotDelivered` while that fails |
  | `AppRoleSecretID` | no | a new secret ID is generated and delivered; the undelivered one is destroyed. Each new one counts against the write budget, and beyond three undelivered secret IDs the oldest is destroyed before the next is generated (never the one the Secret holds) |
  | `PKIKey`, `PKIIssuer` (exported), `TOTPKey` (generated) | no | `Ready=False`, reason `OutputNotDelivered`, naming the Secret and how to rotate: delete the object in OpenBao and the resource generates a new one, or set `deletionPolicy: Delete`, delete the resource (which deletes the object, with the destructive annotation where the kind needs it) and create it again |

  The last row checks on each read that the owned Secret holds the value; PKI outputs carry
  `key_id`, so a Secret left from an earlier key does not count. A generated `TOTPKey` stores an HMAC
  fingerprint of its URL, keyed with the engine hash key, in `status.id` and in the output Secret's
  `fingerprint` key, so a Secret left over after the key was regenerated out of band is detected as not
  delivered.
- Observe mode makes no remote change: `AppRoleSecretID` destroys retired secret IDs only under
  `managementPolicy: Manage`.

### `BaoEndpoint`, the escape hatch

`BaoEndpoint` writes any payload to any path:

| field | meaning |
|-------|---------|
| `path`, `readPath` | path to write, and an optional different path to read back |
| `data` / `dataSecretRef` | payload as free-form JSON, or from a Secret for secret material |
| `writeOnlyFields`, `ignoreAbsentFields` | drift behaviour |
| `disableRead`, `disableDelete` | for endpoints with no read or no delete |
| `deletePath` | an optional different path to delete |

A typed kind adds validation, references and drift behaviour on top. Because `path` and `deletePath` can name a
mount or a namespace, `BaoEndpoint` is a destructive kind.

## Access models

The `access` group is built on the primitives and writes policies, roles, groups and aliases
through the same engine.

- `AccessLevel` is a named set of capabilities on data and on metadata, cited by grants and
  layouts.
- `AccessGrant` is the machine side. ServiceAccount subjects get one Kubernetes auth role each and
  one shared policy, rendered from rules of the form `mount + path + level`. Paths can use
  `{sa.namespace}` and `{sa.name}`, which OpenBao identity templating renders. CEL requires a broad
  subject (a glob or a selector) to scope every path with `{sa.namespace}`. See
  [templated policies](guides/templated-policies.md).
- `AccessLayout` is the human side. A matrix of role × namespace → level becomes one external group
  per role and OIDC mount, with a group alias and a rendered policy.

An `in-use` finalizer stops a level from being deleted while cited. Removing human access requires
the annotation `obco.dev/allow-disruptive-update: "true"`.

## Validation

- CRD schemas carry formats, enums, patterns and CEL rules for immutability (`self == oldSelf`),
  one-of choices and cross-field checks. Lists and strings carry `maxItems` and `maxLength` so CEL
  stays inside its cost limits.
- No admission webhooks, so no cert-manager dependency ([ADR 0005](adr/0005-cel-validation-without-webhooks.md)).
  Checks that need other objects run at reconcile time and surface as conditions.

## Security model

| threat | control |
|--------|---------|
| tenant makes the operator call any URL | only the platform sets the address, on `BaoServer`; redirects are never followed |
| tenant borrows the operator identity | no injected or filesystem sources on namespaced connections; resolver backstop |
| API server token minted for a tenant SA | audiences required and in `allowedAudiences`; known API server audiences rejected |
| another namespace's Secret read | every `*SecretRef` is same-namespace |
| unrelated Secret overwritten via `writeSecretRef` | only absent or CR-owned Secrets are written |
| weak write-only secret guessed from status | HMAC-SHA256 keyed by the operator |
| two tenants fight over one path | path index |
| CR deleted from Git removes data | `Orphan` default + destructive guard |
| leaks | events name keys only; logs carry no tokens or bodies |
| root token left behind | self-init creates the role and revokes root (example) |
| compromised manager reads every Secret and mints a token for any ServiceAccount | residual risk in the default cluster-wide install ([RR-01](security/threat-model.md#residual-risks-and-recommendations)); `watchNamespaces` replaces the cluster-wide grants with a Role per namespace |

The HMAC key is the immutable Secret `openbao-config-operator-hash-key` (flag
`--hash-key-secret`) in the operator namespace (`POD_NAMESPACE`), created with 32 random bytes on
first start. It cannot be rotated without rewriting every write-only field once.

Operator permissions: Secrets get/list/watch (references; the cache keeps metadata
only), Secrets create/update (outputs and the HMAC key), ConfigMaps and Namespaces get/list/watch (CA
bundles, namespace selectors and the pause annotation), `serviceaccounts/token` create
(TokenRequest), cluster-wide by default and per namespace with `--watch-namespaces`. In OpenBao: its own role,
used only by `ClusterBaoConnection`. Other residual risks: one-time outputs live
in Kubernetes Secrets (etcd encryption and RBAC apply), and drift in write-only fields is
invisible. Details in [security](security.md) and the [threat model](security/threat-model.md).

## Scale and drift

Estimate scheduled checks per second by dividing the number of enabled resources
in each tier by its interval in seconds and adding the results. Actual HTTP traffic
depends on how many requests an adapter makes and which reads it can share
([ADR 0014](adr/0014-drift-tiers-and-request-budget.md)).

- Access-critical resources default to 15 minutes. These include `ACLPolicy`, `AuthMount`,
  the `auth` group, `Audit`, `IdentityGroup`, `IdentityGroupMembership`, `AccessGrant`,
  `AccessLayout` and `SSHZeroAddressConfig`.
- Other engine-managed resources default to one hour. The engine adds jitter to spread
  the load. Set `spec.driftInterval` to override the interval for an object or
  `spec.driftDetection: Disabled` to stop scheduled checks.
- `BaoServer.spec.rateLimit`: one token bucket shared by every connection to that server; drift
  reads wait, spec-change reconciles go first; `obco_drift_lag_seconds` shows the lag.
- Mount reads are shared: kinds that look up a mount share one read of `sys/mounts` or `sys/auth` per connection,
  OpenBao namespace and table for 2 s, not one read per object, so a large mount table is not read N times. An
  out-of-band mount change can show up to 2 s later.
- One active replica with leader election, on by default because creates are serialised only within one
  process (`--leader-elect=false` for a single replica without the lease RBAC). Watches are field-indexed.

The cost model, from the [load test](operate/load-testing.md) on one overloaded laptop (so latencies are
pessimistic; counts are exact):

- **Mount writes are the ceiling.** OpenBao takes one server-wide lock for every mount enable, tune and disable,
  whatever the namespace, so mount creation and deletion run at about 12 to 19 mounts per second however many
  workers the operator runs.
- **OpenBao memory grows with namespaces:** about 1.7 MiB per namespace in the namespace-tree run.
- **The operator idles at about 3,900 to 4,400 goroutines**, from the workers, informers and queues of its
  controllers, flat across every scenario.

The figures come from one laptop and have not been repeated on other hardware.

## OpenBao-native features

The design leans on features only OpenBao has:

- self-init (2.4): the operator's mount, role and policy at first boot, transient root revoked;
- namespaces: the unit of tenancy; `BaoNamespace` handles the asynchronous delete;
- OCI plugins (2.5): `Plugin` registers what the server configuration downloads;
- `sys/workflows` (2.6): the `BaoWorkflow` kind;
- `JWTCELRole`: JWT roles with CEL, an OpenBao-only kind.

Horizontal read scaling (2.5) and namespace sealing (2.6) are not used yet; the
[roadmap](maintainers/roadmap.md) tracks them. OpenBao 2.6 dropped `performance_standby` and `last_wal` from
`sys/health` and deprecated the built-in LDAP, Kerberos and RADIUS methods in favour of openbao-plugins.

## Operational safety

- **Observe mode and import** ([ADR 0016](adr/0016-observe-mode-and-import-tool.md)). `spec.managementPolicy:
  Observe` reads and reports drift (`Synced` reason `Drifted` with the differing keys, or `Observed` when equal)
  and never writes or deletes; no finalizer. `cmd/obc-import` reads a live server and emits CR YAML with
  `managementPolicy: Observe` and `creationPolicy: Adopt`, so a running OpenBao is adopted incrementally.
- **Write-once fields for rotated root credentials** ([ADR 0017](adr/0017-write-once-fields-for-rotated-root-credentials.md)).
  Sent on create and when a rotation nonce changes, never re-sent otherwise, so a stale Secret does not undo a
  rotate-root inside OpenBao.
- **Write circuit breaker** ([ADR 0018](adr/0018-write-circuit-breaker.md)). Rewrites of objects the operator
  already owns, with an unchanged spec and unchanged input Secrets, are capped per `BaoServer`
  (`--write-budget-per-minute`). Creates, adoptions, spec changes and changed input Secrets (a new
  `status.writeOnlyHash`) are user-intended and exempt, so onboarding and Secret rotation are not throttled; a
  regenerated one-time output (a new secret ID while the last one is undelivered) is not exempt. At the cap the
  engine holds further rewrites to that server, sets `Synced=False` with reason `WriteBudgetExceeded` (a stable
  message, so retries do not patch status) and an event, and spreads the retries over the next minute. The
  budget lives in process memory, so a restart starts a fresh window.
- **Pause** ([ADR 0019](adr/0019-pause-annotation.md)). `obco.dev/paused: "true"` on an object, its
  Kubernetes namespace or its `BaoServer` stops reconciling (no reads, writes or deletes; a deletion keeps
  the finalizer) with reason `Paused`. The primary watch also handles changes to pause
  and destructive-delete approval on the resource itself. Only `AccessLayout` adds
  `obco.dev/allow-disruptive-update` to that watch. Unrelated annotation edits
  do not enqueue the layout through its primary watch.
- **CRD versioning without webhooks** ([ADR 0020](adr/0020-crd-versioning-without-webhooks.md)). Version bumps
  stay schema-compatible (additive; storage version migration with kube-storage-version-migrator). A conversion
  webhook only if a breaking change is unavoidable.
- **One writer cluster per OpenBao namespace** ([ADR 0021](adr/0021-one-writer-cluster-per-namespace.md)). The
  server-side marker carries a cluster id (`--cluster-id`, by default the UID of `kube-system`) and the CR UID; a
  marker from another cluster gives `Conflict`.
- **Audit attribution** ([ADR 0022](adr/0022-audit-attribution-header.md)). Every request carries
  `X-Openbao-Config-Resource: <group>/<kind>/<k8s-namespace>/<name>`; an `AuditRequestHeader` example
  (`examples/sys/auditrequestheader-attribution.yaml`) makes OpenBao log it, so each audit entry traces to a Git
  object.
- **Tenant object limits.** Kubernetes `ResourceQuota` object counts (`count/aclpolicies.sys.obco.dev` and
  so on) stop one tenant from exhausting the drift budget; see [tenant quotas](operate/tenant-quotas.md).

## Plugin support

Three independent steps make an external backend usable.

1. The server administrator supplies the executable or OCI plugin to OpenBao.
2. The built-in `Plugin` controller manages the catalogue entry, including the
   name, type, version and checksum. A mount using `pluginRef` waits for the
   referenced resource with `ReferenceNotReady`. If OpenBao rejects mount
   enablement because the plugin is missing, the mount reports
   `PluginNotRegistered`.
3. To manage backend-specific resources, enable `pluginKinds.enabled` in the
   Helm chart. It installs the experimental CRDs and enables their controllers
   with `--enable-plugin-kinds`. This setting alone installs no plugin on the server.

The [directory labs](project/labs/ldap-pki.md) exercise six LDAP kinds with
OpenLDAP. A separate FreeIPA scenario uses the LDAP auth plugin. These tests
do not establish support for all 52 experimental kinds.

## Observability

The metrics below show whether the design rules hold. Their meaning, label values, example queries and alert
rules are in [observability](operate/observability.md).

| metric | labels | shows |
|--------|--------|-------|
| `obco_requests_total` | connection, method, code | the request load on OpenBao, retries included |
| `obco_request_duration_seconds` | connection, method | OpenBao latency |
| `obco_logins_total` | connection, result | rule 2: flat at rest |
| `obco_token_renewals_total` | connection, result | rule 2: tokens are renewed, not replaced by logins |
| `obco_writes_total` | kind | rule 1: zero at rest |
| `obco_drift_repairs_total`, `obco_conflicts_total` | kind | out-of-band changes repaired; passes refused under rule 4 |
| `obco_drift_lag_seconds` | connection | how far drift reads run behind their schedule |
| `obco_resource_ready` | kind, namespace, name, reason | rule 10: each resource is `Ready`, and why not |
| `obco_write_budget_exhausted_total` | server | the write circuit breaker held writes back |
| `obco_connection_ready` | kind, namespace, name | each connection can log in and serve clients |

Events name the keys that differed, never values ([events](reference/status-and-events.md#events)). Logs never
contain tokens, secret values or OpenBao response bodies.

## Verification { #ci-gates }

The [verification guide](project/verification.md) describes the checks selected
for a pull request, the nightly matrix and the release gates. The
[API report](api-coverage.md) measures path coverage. The [field inventory](project/labs/coverage-gaps.md)
records what evidence exists for each spec field. Neither establishes that an
application can use the resulting configuration.

The [kind integration labs](project/labs/ldap-pki.md) check behaviour on disposable
clusters. The lab runner can reuse one kind cluster across profiles and writes
the combined results to `lab-junit.xml`. Each profile tests a different boundary.

| Profile | What the test checks |
|---|---|
| [`rabbitmq`](project/labs/coverage-gaps.md#rabbitmq-lease-lifecycle) | A workload authenticates through Kubernetes, obtains two broker accounts and checks topic isolation and independent revocation. |
| `ownership` | Two connections compete for one password policy. The owner repairs drift, the contender reports `Conflict`, and an orphan can be adopted. |
| `groups` | Keycloak login resolves 300 external groups per user. Removing an internal membership revokes inherited access while preserving direct grants. |
| `ldap`, `freeipa` | A directory identity can use its own KV folders, sign permitted CSRs and decrypt authorised Transit ciphertext. Other tenants cannot use those grants. |
| `pki` | cert-manager obtains certificates in root and two child namespaces. Signed revocation lists distinguish retired certificates from their replacements. |
| `transit` | An application uses Transit keys. The lab checks key rotation, rewrapping and export restrictions. |
| `db-postgresql` | The lab checks dynamic credential leases and password rotation for a static database user. |
| `audit` | Root audit devices record requests with distinct HMACs. The lab checks permissions, retention and guarded deletion. |

For runtime version evidence and remaining gaps, see [compatibility](reference/compatibility.md)
and [known limitations](reference/limitations.md#verification).

## Delivery

The [release workflow](maintainers/release-process.md) checks that a new protected
version tag has an authorised signature. A manual run performs a dry run and publishes
nothing. Each release uses the same version for the multi-architecture image
(`linux/amd64` and `linux/arm64`), OCI Helm chart, `install.yaml` and `crds.yaml`.

[Verify the release](security/hardening.md#verify-the-release) describes the signatures,
SBOMs and build provenance for each artifact. The chart package also has Helm
provenance in a `.prov` file for `helm install --verify`.

## Related

- [Concepts](concepts/index.md)
- [Security](security.md)
- [Constants and timings](reference/constants.md)
