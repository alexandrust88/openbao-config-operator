---
title: Test OpenBao credential delivery and Transit encryption on kind
description: "Run the ESO credential-delivery and transit application labs from a clone of this repository."
---

# Test OpenBao credential delivery and Transit encryption on kind

Choose the `eso` or `transit` profile in the [integration lab](../../tutorials/local-lab.md#choose-a-scenario)
to run these checks in GitHub Actions. For deployment examples without the lab
harness, see [Generate an application credential and deliver it with ESO](../../tutorials/generated-credentials.md)
and [Encrypt application data with OpenBao Transit](../../tutorials/application-encryption.md).

## Prerequisites

For a local run, use the [local lab prerequisites](../../tutorials/local-lab.md#prerequisites).
Run these commands from the repository root, then choose one scenario.

```bash
export LAB_CONTEXT=kind-openbao-config-operator-lab
make lab-up
export KUBECONFIG="$PWD/.tmp/lab/${LAB_CONTEXT#kind-}/kubeconfig"
```

## Run the ESO profile

```bash
make lab-eso
kubectl -n obco-lab get randomsecrets,passwordpolicies
kubectl -n obco-lab-alpha get externalsecrets,secrets
```

The Make target creates both tenants and their KV mounts, configures Kubernetes auth
using the namespace’s `kube-root-ca.crt` ConfigMap, installs External
Secrets Operator (ESO) and applies the [credential manifests](../../../examples/recipes/generated-credentials/credentials.yaml)
in `lab-alpha` and `lab-beta`. The assertions check the following transitions.

| Change | Expected result |
| --- | --- |
| Create a credential and add an unrelated KV key | ESO projects only the password into the application Secret. |
| Change generator settings | The stored password and KV version stay unchanged. |
| Change `refreshNonce` | OpenBao gets a new password. ESO delivers it and the unrelated KV key survives. |
| Delete the ESO-owned Secret | ESO recreates it with the same password. |
| Remove the ExternalSecret and orphan the RandomSecret | The projection disappears. The OpenBao value survives deletion and re-adoption. |
| Authenticate as the other tenant or attempt a write | OpenBao returns HTTP 403. |

## Run the Transit profile

On a fresh lab, run the workload and inspect the operator resources.

```bash
make lab-transit
kubectl -n obco-lab get transitkeys,kubernetesauthroles,aclpolicies
```

The target builds `examples/apps/transit`, loads the image into kind and runs
Kubernetes Jobs. The application uses Kubernetes authentication to encrypt and
decrypt data. The harness checks rotation, rewrap, cross-key migration, denied
operations and the destructive deletion guard. For a separate workload that
encrypts a signed certificate and exercises the decryption version floor, see
[the LDAP and FreeIPA scenarios](ldap-pki.md#follow-an-identity-from-login-to-certificate-encryption).

The transit profile creates and deletes dedicated test keys. An absent deletion-test CR after a
successful run is expected. Automatic rotation has a minimum one-hour period; a short run can
verify configuration but cannot prove that an hour elapsed. External-key providers and
cryptographic certification are outside these labs.

## Clean up

```bash
bin/kind delete cluster --name openbao-config-operator-lab
```

Deleting the lab removes its OpenBao storage. `deletionPolicy: Orphan` on a `TransitKey` or
`RandomSecret` does not survive destruction of that storage.
