# Deploy OpenBao and its configuration operator with GitOps

These examples use public Helm repositories and this public Git repository. No repository
credentials are required. Choose Argo CD or Flux for a cluster; both manage the same OpenBao
and operator resources.

| Directory | Contents |
| --- | --- |
| [argocd/](argocd/) | Argo CD Helm values, AppProjects, root Application and three child Applications |
| [flux/](flux/) | Flux bootstrap, Git and Helm sources, HelmReleases and ordered Kustomizations |
| [openbao/](openbao/) | Shared OpenBao Helm values |
| [databases/](databases/) | Shared database chart and values, plus Argo CD applications for PostgreSQL in root and `lab-alpha` |
| [config/](config/) | Operator connection and root/tenant policies, auth methods and secrets engines |

The charts have explicit release versions. Application configuration lives in ordinary YAML,
so you can review changes, fork the repository and substitute your own values. Argo CD pulls the operator chart from the public Helm repository. Flux uses the published
OCI chart pinned by digest.

[Run the Argo CD lab](../docs/how-to/argocd-lab.md) and [Run the Flux lab](../docs/how-to/flux-lab.md)
list the files, the wave and dependency order, the bootstrap Secrets, the trust boundary and cleanup.
To deploy this example step by step on your own cluster, follow
[Deliver OpenBao configuration with Argo CD](../docs/guides/argocd.md) or
[Deliver OpenBao configuration with Flux](../docs/guides/flux.md).

To exercise either example in a fresh disposable kind cluster:

```sh
make lab-argocd
# Or, on a separate cluster:
make lab-flux
```

CI runs both commands weekly, on manual dispatch and against the public head commit of relevant pull requests. They verify released-chart
installation, root and child namespace access, transit operations and drift correction. They do
not push Git commits. The operator's separate e2e suite tests an image built from current source.

The sample storage and locally generated TLS/bootstrap credentials are for a disposable cluster.
For a persistent deployment, set your storage class and capacity, provide managed TLS and sealing
material, and configure authentication for your organisation before granting access.
