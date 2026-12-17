---
description: "Understand OpenBao configuration reconciliation, ownership, tenancy and deletion before designing a GitOps deployment."
---

# How OpenBao configuration reconciliation works

Suppose a team stores an `ACLPolicy` in Git. Its GitOps controller applies the resource to
Kubernetes. OpenBao Config Operator reads the policy in OpenBao, compares it with the
declared policy and writes it only when needed. If someone edits the policy directly
in OpenBao, a later drift check can restore the declared rules.

## What the operator does

Most managed resources describe one OpenBao object. An `AuthMount` enables a login
method, a `KubernetesAuthRole` binds workloads to policies and a `TransitKey` configures a
key. Applications log in and use the key directly. For higher-level workflows,
`AccessGrant` and `AccessLayout` can manage several related objects together.

The operator assumes an [existing OpenBao server](../reference/compatibility.md).
It does not deploy, initialise, unseal or upgrade the server. Some resources can
deliver generated values to an owned Secret. For ongoing secret delivery, see
[how External Secrets Operator fits](why.md) and [ADR 0007](../adr/0007-no-secret-sync.md).

## Servers, connections and the tenant boundary

A tenant is a team or workload that shares the operator with other teams. Kubernetes
RBAC controls who may declare configuration. The selected connection determines which
OpenBao identity acts on that declaration, and OpenBao policies limit its permissions.
The two namespace names can differ.

```mermaid
flowchart TD
    subgraph k8s["Kubernetes namespace payments"]
        policy["ACLPolicy: reader"] -->|connectionRef| conn["BaoConnection: team"]
    end
    conn -->|serverRef| server["BaoServer: production"]
    server -->|address and TLS trust| bao["OpenBao cluster"]
    conn -->|base namespace| base["team-a"]
    bao --> base
    base -->|relative namespace staging| child["team-a/staging"]
    child --> target["sys/policies/acl/reader"]
```

In this example, the platform team creates the server and connection. The team
that owns the policy sets `spec.connectionRef.name: team`, `spec.openbaoNamespace: staging`
and `spec.name: reader`. Only the connection's base namespace and the resource's
relative namespace form the target namespace in OpenBao.

| Connection | Which Kubernetes namespaces can use it? | Where do credentials come from? |
| --- | --- | --- |
| `BaoConnection` | Resources in the connection's own namespace, provided `BaoServer.spec.allowedNamespaces` selects it | A ServiceAccount or Secret in that Kubernetes namespace |
| `ClusterBaoConnection` | Resources in namespaces selected by the connection's own `spec.allowedNamespaces` | A platform-selected identity, which can include the operator's own projected token |

An unset namespace selector admits no namespaces. An empty selector (`{}`) admits all.
For a namespaced ServiceAccount login, the operator checks each audience against the
server's allowlist and rejects known Kubernetes API server audiences before requesting
a token. The default chart's tenant editor cannot create or edit connections.
See [connection fields and authentication](../reference/connections.md) and
[the tenant boundary](../architecture.md#connections-and-the-tenant-boundary).

## Common spec and status

Resources managed by the generic engine share [common spec fields](../architecture.md#common-spec).
The connection reference and relative OpenBao namespace are immutable. The creation,
management and deletion policies govern separate decisions. `BaoServer`, the two
connection kinds and `AccessLevel` have their own schemas and controllers.

For a managed resource, check both conditions against `metadata.generation`.

| What you see | How to interpret it |
| --- | --- |
| `Ready=True` and `Synced=True` for the current generation | The last pass succeeded. In observe mode the comparison found no drift in the fields it could check. |
| `Ready=True` and `Synced=False` with `Drifted` | The operator observed a difference and left the OpenBao object unchanged. |
| An older `Ready=True` and a current `Synced=False` | A previous generation succeeded. Check the current sync reason before relying on the change. |
| `status.observedGeneration` matches, but the conditions do not both show success | The operator has seen this generation. That alone does not establish convergence. |

See [status and events](../reference/status-and-events.md) for all reasons and
[troubleshooting](../operate/troubleshooting.md) for recovery steps.

## The engine

The shared engine resolves connections, checks ownership and updates conditions.
Each adapter defines the OpenBao path, payload and comparison rules. For example,
an `ACLPolicy` can use `spec.accessorRefs` to resolve an auth mount's accessor before
writing the policy. OpenBao evaluates the identity template later, when the workload
uses its token. See [templated policies](../guides/templated-policies.md).

### One reconcile, and when the next one runs

This diagram follows an unpaused, live resource on a pass that reads OpenBao.
[The full sequence](../architecture.md#reconcile-sequence) includes connection
checks, finalizers, rate limits and error handling.

```mermaid
flowchart TD
    spec["Resolve the connection and inputs"] --> mode{"Management policy"}
    mode -->|Observe| compare["Read and compare without claiming the path"]
    compare --> result["Report Observed, Drifted or NotFound"]
    mode -->|Manage| owner{"Can this resource manage the path?"}
    owner -->|No| stop["Report the reason and leave OpenBao unchanged"]
    owner -->|Yes| diff{"Does the object need a write?"}
    diff -->|No| ready["Report success"]
    diff -->|Yes| write["Apply the change and verify it where readable"]
    write -->|Matches| ready
    write -->|Differs| failed["Report OutOfSync and retry"]
```

A change to the spec or a watched input can queue a new pass. Drift detection
also schedules reads. The defaults are 15 minutes for access-critical resources
such as `ACLPolicy` and one hour for standard resources, with ±20% jitter.
`spec.driftInterval` overrides the interval. Disabling scheduled drift checks
still allows event-driven reconciliation. See [scale and drift](../architecture.md#scale-and-drift).

Some changes are invisible to a read. For a write-only password the operator keeps
a keyed hash of the desired input in status. It can detect that the source Secret
changed, but cannot detect a password changed directly in OpenBao. A write-once
credential that OpenBao rotates has a separate [rotation nonce](../adr/0017-write-once-fields-for-rotated-root-credentials.md).

### Ownership and adoption

Consider two `ACLPolicy` resources with different Kubernetes names that both target
`sys/policies/acl/reader` in `team-a/staging` on the same server. Even with different
connections, they compete for the same object. Once the older resource owns it,
the newer one reports `Conflict`. Changing the second resource's creation policy
does not override that claim.

For a first reconciliation of a regular managed object with no competing claim,
the operator uses `spec.creationPolicy` as follows.

| Policy | Object is absent | Object exists and is unowned |
| --- | --- | --- |
| `Create` (default) | Create it | Report `Conflict` |
| `Adopt` | Report `NotFound` | Take ownership and reconcile it |
| `CreateOrAdopt` | Create it | Take ownership and reconcile it |

Singleton settings that already exist with defaults can be adopted under any creation
policy. Memberships and AppRole secret IDs have [specific shared-path rules](../architecture.md#ownership).
To inspect a live object before taking ownership, start with
[`managementPolicy: Observe`](../guides/import.md).

The operator records the path and server identity in status. `IdentityEntity`,
`IdentityGroup`, `BaoNamespace` and `KVSecretMetadata` also carry an ownership marker
in OpenBao. A different OpenBao cluster at the same address can trigger
`ServerChanged`. See [backup and restore](../operate/backup-restore.md) before
moving resources between clusters.

### What happens when GitOps removes a resource?

With the default `deletionPolicy: Orphan`, deleting the `ACLPolicy` leaves the policy
in OpenBao. With `Delete`, the operator uses a finalizer to remove the acquired
policy after checking ownership. A resource in observe mode never deletes the remote
object.

Destructive operations such as removing a mount also require
`obco.dev/allow-destructive-delete: "true"`. A paused resource holds its existing
finalizer until resumed. Deleting a Kubernetes namespace can cause the operator to
orphan an object if the connection is unavailable or the destructive annotation
is missing. Deleting a managed `BaoNamespace` can remove the OpenBao objects inside
it. Review [deletion safeguards](../architecture.md#deletion) before enabling pruning.

## Kinds

Browse the [kind catalogue](../kinds.md) by feature or the
[API reference](../reference/api/index.md) for individual fields. External plugin
kinds require `--enable-plugin-kinds`. For an uncovered configuration path,
[`BaoEndpoint`](../architecture.md#baoendpoint-the-escape-hatch) accepts a payload
subject to the connection's permissions.

The `access` group builds on the primitives: `AccessLevel` names a set of capabilities,
`AccessGrant` gives workloads access through Kubernetes auth roles and
[templated policies](../guides/templated-policies.md), and `AccessLayout` gives people access through OIDC
groups.
