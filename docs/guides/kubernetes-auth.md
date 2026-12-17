---
title: Configure OpenBao Kubernetes authentication with GitOps
description: Use AuthMount, KubernetesAuthConfig and KubernetesAuthRole resources to bind a workload ServiceAccount to an OpenBao ACL policy.
---

# Configure Kubernetes authentication

Workloads log in to OpenBao with their ServiceAccount token and receive a token with the
policies assigned to their role. You declare the auth method, its configuration and the role as Kubernetes resources,
and the OpenBao Config Operator writes them to OpenBao.

## Before you begin

- The operator is installed and the `BaoConnection` named `openbao` in the Kubernetes namespace
  `openbao-config` is `Ready` ([Install](../get-started/install.md),
  [Connect to OpenBao](../get-started/connect.md)).
- The connection's OpenBao policy allows these paths
  ([OpenBao policy for the operator](../operate/openbao-policy.md)):

    ```hcl
    path "sys/auth"                 { capabilities = ["read"] }
    path "sys/auth/kubernetes"      { capabilities = ["create", "read", "update", "delete", "sudo"] }
    path "sys/auth/kubernetes/tune" { capabilities = ["create", "read", "update", "delete", "sudo"] }
    path "auth/kubernetes/config"   { capabilities = ["create", "read", "update", "delete"] }
    path "auth/kubernetes/role/app" { capabilities = ["create", "read", "update", "delete"] }
    ```

    Append these lines to `openbao-configurer.hcl`, the connection's policy from Connect to OpenBao,
    and write it again with `bao policy write openbao-configurer openbao-configurer.hcl`.

    If you chose Kubernetes auth in Connect to OpenBao, the mount `kubernetes` and its configuration
    exist already and the operator's own connection logs in through them: append only the
    `auth/kubernetes/role/app` line and go to step 3. Keeping that path specific to
    `app` prevents the connection from modifying its own login role through this grant.

- The `ACLPolicy` named `app-read` from [Manage OpenBao policies with Kubernetes](policies.md) is
  `Ready`.
- The `bao` CLI, with `BAO_ADDR` and a token that can read the paths in the last step.

## 1. Enable the auth method

An `AuthMount` enables the Kubernetes auth method at `auth/kubernetes`. Skip steps 1 and 2 when
the mount exists already (see Before you begin) or someone else manages the method. To manage an
existing mount from Git instead, add `creationPolicy: Adopt` to the `AuthMount` and the
`KubernetesAuthConfig`; the default, `Create`, refuses an existing object with the reason
`Conflict`. An adopted `KubernetesAuthConfig` replaces the configuration logins use, so give it
the values that work today. Save this as `auth-mount.yaml`:

```yaml
apiVersion: sys.obco.dev/v1alpha1
kind: AuthMount
metadata:
  name: kubernetes
  namespace: openbao-config
spec:
  connectionRef:
    name: openbao
  path: kubernetes
  type: kubernetes
```

```bash
kubectl apply -f auth-mount.yaml
kubectl -n openbao-config wait authmount/kubernetes --for=condition=Ready --timeout=2m
```

## 2. Configure token review

OpenBao validates workload tokens through the Kubernetes TokenReview API. This example
runs OpenBao in the workload cluster and uses its projected ServiceAccount token. Check
that OpenBao's ServiceAccount can create TokenReviews. Adjust the namespace and name
for your installation.

```bash
kubectl auth can-i create tokenreviews.authentication.k8s.io \
  --as=system:serviceaccount:openbao:openbao
```

If the answer is `no`, have the cluster administrator grant TokenReview access to the
OpenBao server. The OpenBao chart provides the `server.authDelegator.enabled` option.

Save this as `auth-config.yaml`. The operator reads the Kubernetes API CA from the
ConfigMap in `openbao-config` and reconciles the mount when that bundle rotates.

```yaml
apiVersion: auth.obco.dev/v1alpha1
kind: KubernetesAuthConfig
metadata:
  name: kubernetes
  namespace: openbao-config
spec:
  connectionRef:
    name: openbao
  mountPath: kubernetes
  kubernetesHost: https://kubernetes.default.svc:443
  kubernetesCACertFrom:
    configMapKeyRef:
      name: kube-root-ca.crt
      key: ca.crt
```

```bash
kubectl apply -f auth-config.yaml
kubectl -n openbao-config wait kubernetesauthconfig/kubernetes --for=condition=Ready --timeout=2m
```

### Choose the CA source

The CA here lets **OpenBao trust the Kubernetes API**. The CA on
[`BaoServer`](../get-started/connect.md#1-declare-the-server) lets **the operator
trust OpenBao**. They authenticate different endpoints.

Both [`KubernetesAuthConfig`](../reference/api/auth.md#kubernetesauthconfig) and
[`KubernetesSecretsConfig`](../reference/api/secrets.md#kubernetessecretsconfig)
accept at most one CA source. A reference resolves in the Kubernetes namespace
of the resource, even when the workload runs in a different namespace.

| Source | When to use it |
| --- | --- |
| `kubernetesCACertFrom.configMapKeyRef` | A controller publishes a public CA bundle in the resource's namespace. |
| `kubernetesCACertFrom.secretKeyRef` | A certificate controller publishes a Secret. Select only the CA certificate key. |
| `kubernetesCACert` | Your configuration already supplies inline PEM. Keep the existing multiline string. |
| Omitted | OpenBao uses its mounted cluster CA when local fallback is enabled. |

To use a Secret instead, replace the entire `kubernetesCACertFrom` block with this fragment.

```yaml
kubernetesCACertFrom:
  secretKeyRef:
    name: workload-cluster-ca
    key: ca.crt
```

The referenced key must contain only PEM certificates, up to 65,536 bytes.
OpenBao returns the CA on read. Never select a private key. When OpenBao runs outside
the workload cluster, use a reachable API address, set `disableLocalCAJWT: true`, and
supply a reviewer JWT through `tokenReviewerJWTSecretRef` with a rotation mechanism.

## 3. Create a role

A `KubernetesAuthRole` binds a ServiceAccount name and its Kubernetes namespace to policies. This
one admits the ServiceAccount `app` in the Kubernetes namespace `apps`; create them if they do not
exist:

```bash
kubectl create namespace apps --dry-run=client -o yaml | kubectl apply -f -
kubectl -n apps create serviceaccount app --dry-run=client -o yaml | kubectl apply -f -
```

`policyRefs` makes the role wait until the `ACLPolicy` is `Ready`, then attaches its OpenBao policy.
Save this as `app-role.yaml`:

```yaml
apiVersion: auth.obco.dev/v1alpha1
kind: KubernetesAuthRole
metadata:
  name: app
  namespace: openbao-config
spec:
  connectionRef:
    name: openbao
  mountPath: kubernetes
  name: app
  boundServiceAccountNames:
    - app
  boundServiceAccountNamespaces:
    - apps
  audience: openbao
  tokenTTL: 15m
  policyRefs:
    - name: app-read
```

```bash
kubectl apply -f app-role.yaml
```

Token limits, bound CIDRs and the Kubernetes namespace selector are in the example with
[every field](../reference/examples/auth.md#kubernetesauthrole).

Set `audience` and have the workload request a token for it. A role without an audience accepts
any token the API server signed for the ServiceAccount, including the automounted one, which is
also a Kubernetes API credential.

Bind one ServiceAccount name per role where you can. `"*"` in `boundServiceAccountNames` or
`boundServiceAccountNamespaces` lets every matching ServiceAccount use the role's policies.

!!! warning "Tenants writing their own roles"
    A tenant connection that may write roles could bind ServiceAccounts of another Kubernetes
    namespace. Pin `bound_service_account_namespaces` with `allowed_parameters` in the tenant's
    OpenBao policy: [OpenBao policy: tenant operator](../operate/openbao-policy.md#tenant-operator-in-a-child-namespace).

## 4. Check that it worked

The role is `Ready`:

```bash
kubectl -n openbao-config wait kubernetesauthrole/app --for=condition=Ready --timeout=2m
```

After a later edit, check `Synced` as well, because `Ready` keeps its last value while a write
fails:

```bash
kubectl -n openbao-config get authmounts,kubernetesauthconfigs,kubernetesauthroles
```

OpenBao holds the role. Set the CLI to the same OpenBao namespace as the connection:

```bash
bao read auth/kubernetes/role/app
```

Log in as the workload with a token for the role's audience:

```bash
kubectl -n apps create token app --audience openbao |
  bao write -field=token_policies auth/kubernetes/login role=app jwt=-
```

The output should include `app-read`. The JWT travels on standard input and the CLI prints only policy names.

## Troubleshooting

| symptom | check |
|---------|-------|
| `AuthMount` or `KubernetesAuthConfig` reports `Conflict` | the mount or its configuration exists already, for example from Connect to OpenBao: skip steps 1 and 2, or set `creationPolicy: Adopt` (step 1) |
| `AuthMount` reports `PermissionDenied` | enabling and tuning an auth method needs `sudo` on `sys/auth/kubernetes` and `sys/auth/kubernetes/tune` |
| `KubernetesAuthConfig` reports `ReferenceNotReady` | verify the referenced CA bundle and any reviewer JWT key in the resource's namespace |
| role reports `ReferenceNotReady` | the `ACLPolicy` in `policyRefs` exists in the role's Kubernetes namespace and is `Ready` |
| role reports `ReconcileError` and names a policy | the `ACLPolicy` uses the same `connectionRef` and `spec.openbaoNamespace` as the role |
| login fails with `permission denied` and `service account name not authorized` | `boundServiceAccountNames` and `boundServiceAccountNamespaces` |
| login fails with `invalid audience` | the token was requested without `--audience`, or for another audience than the role's `audience` |
| login fails with a TokenReview error | the reviewer ServiceAccount's `system:auth-delegator` binding, `kubernetesHost` and the CA certificate |

## Related

- API reference: [AuthMount](../reference/api/sys.md#authmount),
  [KubernetesAuthConfig](../reference/api/auth.md#kubernetesauthconfig),
  [KubernetesAuthRole](../reference/api/auth.md#kubernetesauthrole),
  [ACLPolicy](../reference/api/sys.md#aclpolicy).
- [Manage OpenBao policies with Kubernetes](policies.md): declare and verify the ACL before
  attaching it to a role.
- [Grant KV access with access levels, grants and layouts](access-model.md): `AccessGrant` writes
  the policy and one role per subject for you.
- [Write OpenBao templated policies with Kubernetes](templated-policies.md): one policy for many
  ServiceAccounts.
