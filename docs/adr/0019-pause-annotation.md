---
description: "Design decision for OpenBao Config Operator: pause annotation. Rationale, constraints and consequences."
---

# 0019. Pause annotation

Status: accepted; implemented. Date: 2026-11-14.

## Context

During an incident, a server migration or a restore, operators need to stop the operator from
touching some objects or a whole server without scaling it down for every tenant.

## Decision

Apply `obco.dev/paused: "true"` to a managed object, its Kubernetes namespace or its
`BaoServer` to suspend OpenBao reads, writes and deletes. The object reports `Paused`
and retains its finalizer during deletion. [ADR 0025](0025-move-the-api-to-obco-dev.md)
records the change from the original annotation prefix.

## Consequences

- Scope is chosen by where the annotation goes: one object, one tenant namespace or one server.
- A paused object shows stale status; the reason makes that visible.
- [Status and events](../reference/status-and-events.md) explains when reconciliation resumes.
