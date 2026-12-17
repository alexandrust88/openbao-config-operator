---
title: Encrypt application data with OpenBao transit
description: "Grant a workload encrypt and decrypt access to a transit key through Kubernetes authentication, then rotate the key and rewrap ciphertext."
---

# Encrypt application data with OpenBao transit

Give a workload encrypt and decrypt access to a transit key managed by OpenBao Config Operator,
then rotate the key and rewrap ciphertext. The application authenticates with its ServiceAccount;
it never receives an OpenBao administrator token or the key material.

## Before you begin

- The operator is installed and the `BaoConnection` named `openbao` in the Kubernetes namespace
  `openbao-config` is `Ready` ([Install](../get-started/install.md),
  [Connect to OpenBao](../get-started/connect.md)).
- The connection's OpenBao policy allows these paths
  ([OpenBao policy for the operator](../operate/openbao-policy.md)):

    ```hcl
    path "sys/policies/acl/transit-app"     { capabilities = ["create", "read", "update", "delete"] }
    path "auth/kubernetes/role/transit-app" { capabilities = ["create", "read", "update", "delete"] }
    ```

    Append these lines to `openbao-configurer.hcl`, the connection's policy from Connect to OpenBao,
    and write it again with `bao policy write openbao-configurer openbao-configurer.hcl`.

- The `TransitKey` `app-encryption` (key `app` on the mount `transit`) from
  [Manage transit encryption keys](../guides/transit.md) is `Ready`.
- Kubernetes authentication is configured at the mount `kubernetes` (`AuthMount`,
  `KubernetesAuthConfig`) as in [Configure Kubernetes authentication](../guides/kubernetes-auth.md).
- Bash, the `bao` CLI and a Kubernetes identity that can request a token for
  `apps/app` and patch the example `TransitKey`.
- Before rotating the test key, point `BAO_ADDR` at the same OpenBao server as the
  connection and set `BAO_NAMESPACE` to the key's OpenBao namespace. For the root
  namespace, run `unset BAO_NAMESPACE`. The CLI encrypts and rewraps data using
  these settings, while the operator rotates the key through its connection.
  If GitOps manages the key, coordinate the nonce change in Git to avoid a second
  rotation when the controller restores the previous value.

## 1. Grant the workload encrypt and decrypt

Create a policy that allows only the operations the application needs on this key, then bind the
ServiceAccount `app` in the Kubernetes namespace `apps` to that policy. Save this as
`transit-access.yaml`:

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: apps
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: app
  namespace: apps
---
apiVersion: sys.obco.dev/v1alpha1
kind: ACLPolicy
metadata:
  name: transit-app
  namespace: openbao-config
spec:
  connectionRef:
    name: openbao
  name: transit-app
  policy: |
    path "transit/encrypt/app" { capabilities = ["update"] }
    path "transit/decrypt/app" { capabilities = ["update"] }
    path "transit/rewrap/app" { capabilities = ["update"] }
    path "auth/token/revoke-self" { capabilities = ["update"] }
---
apiVersion: auth.obco.dev/v1alpha1
kind: KubernetesAuthRole
metadata:
  name: transit-app
  namespace: openbao-config
spec:
  connectionRef:
    name: openbao
  mountPath: kubernetes
  name: transit-app
  boundServiceAccountNames:
    - app
  boundServiceAccountNamespaces:
    - apps
  audience: openbao
  tokenTTL: 15m
  tokenNoDefaultPolicy: true
  policyRefs:
    - name: transit-app
```

```bash
kubectl apply -f transit-access.yaml
kubectl -n openbao-config wait aclpolicies.sys.obco.dev/transit-app \
  kubernetesauthrole/transit-app --for=condition=Ready --timeout=2m
```

Keep administration paths and other keys out of this policy. The workload requests a projected
ServiceAccount token with audience `openbao`, logs in at `auth/kubernetes/login` with role
`transit-app`, performs its operation, and revokes its token. A small Go sample that performs
these calls is in [examples/apps/transit](../../examples/apps/transit/).

## 2. Rotate the key and rewrap ciphertext

| operation | what changes | where plaintext appears |
| --- | --- | --- |
| Rotate a key, then rewrap | Ciphertext moves to a newer version of the same key. | Inside OpenBao; the rewrap response contains ciphertext. |
| Migrate to a different key | The application decrypts under the source key and encrypts under the destination key. | Inside OpenBao and the trusted application process. |

Run the following block in Bash. It uses a short-lived workload login for OpenBao
and your existing Kubernetes identity to request rotation. The subshell revokes
the workload token on exit.

The example starts with `rotateNonce: "initial"`. It stops before patching a key
that has already been rotated using another nonce. A change to `rotateNonce`
requests a rotation once. Waiting for `status.rotatedNonce` ensures the controller
has processed this request, even if `Ready` was already true.

```bash
(
  set -euo pipefail
  session=$(kubectl -n apps create token app --audience openbao |
    bao write -field=token auth/kubernetes/login role=transit-app jwt=-)
  test -n "$session"
  workload() { BAO_TOKEN="$session" bao "$@"; }
  trap 'workload token revoke -self' EXIT

  original=$(printf 'hello' | base64 |
    workload write -field=ciphertext transit/encrypt/app plaintext=-)
  kubectl -n openbao-config patch transitkey app-encryption --type=json -p='[
    {"op":"test","path":"/spec/rotateNonce","value":"initial"},
    {"op":"replace","path":"/spec/rotateNonce","value":"rotation-2"}
  ]'
  kubectl -n openbao-config wait transitkey/app-encryption \
    --for=jsonpath='{.status.rotatedNonce}'=rotation-2 --timeout=2m
  rewrapped=$(workload write -field=ciphertext transit/rewrap/app ciphertext="$original")
  before=$(printf '%s' "$original" | cut -d: -f2)
  after=$(printf '%s' "$rewrapped" | cut -d: -f2)
  test "${after#v}" -gt "${before#v}"
  test "$(workload write -field=plaintext transit/decrypt/app ciphertext="$rewrapped")" = aGVsbG8=
  printf 'Verified rewrap from %s to %s and recovered hello\n' "$before" "$after"

  if denial=$(workload write transit/encrypt/other plaintext=aGVsbG8= 2>&1); then
    echo 'Unexpected access to the other key' >&2
    exit 1
  fi
  grep -q 'Code: 403' <<< "$denial"
  echo 'Access to the other key was denied'
)
```

Persist and verify each replacement ciphertext before raising `minDecryptionVersion`
or retiring a key. Rewrapping cannot recover data after the necessary key version
has been destroyed.

!!! warning "Key deletion destroys ciphertext"
    Keeping `deletionPolicy: Orphan` protects against accidental deletion of the custom resource. Destroying the
    OpenBao storage or deleting the key with the destructive-delete guard still loses data that
    depended on that key. See [Keep transit keys non-exportable](../security/transit-key-policy.md).

## 3. Check that it worked

For a new key, expect a change from `v1` to `v2`. A key that has already rotated on
its schedule can start at a higher version. The second line confirms the workload
received HTTP 403 when it tried to encrypt with another key.

```text title="Expected output for a new key"
Verified rewrap from v1 to v2 and recovered hello
Access to the other key was denied
```

Check the version and the last request the operator processed.

```bash
kubectl -n openbao-config get transitkey app-encryption \
  -o custom-columns=VERSION:.status.latestVersion,NONCE:.status.rotatedNonce
```

## Troubleshooting

| symptom | check |
|---------|-------|
| `KubernetesAuthRole` reports `ReferenceNotReady` | the `ACLPolicy` and the Kubernetes auth mount and config are `Ready` |
| login fails with audience or ServiceAccount errors | `audience` on the role matches the projected token; name and Kubernetes namespace match the bindings |
| encrypt fails with permission denied | the policy paths use the mount and key name (`transit/encrypt/app`) |
| JSON patch test failed | The example expects `spec.rotateNonce: initial`. Inspect the current nonce before requesting another rotation. |
| Rotation timed out | Check `Synced` and the operator’s permission to update `transit/keys/app/rotate`. |

## Related

- API reference: [TransitKey](../reference/api/secrets.md#transitkey),
  [ACLPolicy](../reference/api/sys.md#aclpolicy),
  [KubernetesAuthRole](../reference/api/auth.md#kubernetesauthrole).
- [Manage transit encryption keys](../guides/transit.md).
- [Configure Kubernetes authentication](../guides/kubernetes-auth.md).
