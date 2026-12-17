---
description: Find OpenBao Config Operator custom resources, API fields, Helm values, connection settings, status conditions and compatibility requirements.
---

# Reference

Start with the [API reference](api/index.md) to find a kind, inspect its fields or copy an example.
For a first deployment, follow the [quickstart](../get-started/quickstart.md).

## Read a CRD schema

Write the desired configuration under `spec`. The operator reports what it observed under `status`.
For example, the [KubernetesAuthConfig schema](api/auth-kubernetesauthconfig.md) lists the available ways to supply a CA certificate.

- `[]` marks a list item and `<key>` stands for a map key. Replace these markers with actual YAML entries.
- **Required in** means the field is mandatory when you include its parent.
- Check the validation rules on the parent for constraints that involve several fields.
- Select a field name to link directly to it. Use the page's `kubectl explain` command to compare the schema installed in your cluster.

## Look up operator behaviour

| page | look here for |
|------|---------------|
| [API reference](api/index.md) | every kind and field, generated from the CRD schemas, with an example per kind |
| [Examples](examples/index.md) | the curated and generated example manifests, validated against the CRDs |
| [Kind catalogue](../kinds.md) | every kind with its OpenBao path, availability class, roadmap phase and status |
| [Constants and timings](constants.md) | drift intervals, backoffs, retry counts, rate shares, write budget, login and renewal points |
| [API coverage](../api-coverage.md) | how many OpenBao API paths have a typed kind, per OpenBao release |
| [Connections](connections.md) | `BaoServer`, `BaoConnection` and `ClusterBaoConnection` fields, authentication methods, tenant boundary rules, TLS |
| [Status and events](status-and-events.md) | conditions, every reason and what to do about it, status fields, events, print columns |
| [Helm values](helm-values.md) | every chart value with its type, default and constraints |
| [Compatibility](compatibility.md) | supported OpenBao, Kubernetes and Helm versions, the versions they are verified with, image platforms, kind availability classes |
| [Known limitations](limitations.md) | what the current release does not do or does not cover, with workarounds |

## Operations and design

| page | look here for |
|------|---------------|
| [Observability](../operate/observability.md) | metrics, labels, example queries and alert rules, log flags |
| [Troubleshooting](../operate/troubleshooting.md) | symptoms, checks and fixes |
| [Architecture](../architecture.md) | how the operator reconciles resources and which design rules it enforces |
| [Decisions (ADRs)](../adr/README.md) | why the design is the way it is |
