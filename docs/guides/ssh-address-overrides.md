---
title: Configure an SSH OTP address override
description: Manage an OpenBao SSH OTP role's address override with explicit consent, verify its state and restore CIDR restrictions.
---

# Configure an SSH OTP address override

Use `SSHZeroAddressConfig` only when an SSH OTP role must issue credentials for addresses outside its configured CIDRs. Normally, keep the role's `cidrList` and `excludeCIDRList` restrictions instead.

## Prerequisites

- An installed operator and a Ready `BaoConnection` named `openbao` in Kubernetes namespace `openbao-config`.
- An SSH secrets engine mounted at `ssh` in the connection's OpenBao namespace.
- Permission to configure `ssh/roles/*` and `ssh/config/zeroaddress`. Grant the connection only the ACL capabilities needed for these paths: read, create, update and delete.

The [example](../reference/examples/secrets.md#sshzeroaddressconfig) creates an OTP role and its address override:

```sh
kubectl apply -f examples/secrets/sshzeroaddressconfig.yaml
kubectl -n openbao-config wait sshroles.secrets.obco.dev/emergency-otp \
  --for=condition=Ready --timeout=120s
kubectl -n openbao-config wait sshzeroaddressconfigs.secrets.obco.dev/ssh-zero-address \
  --for=condition=Ready --timeout=120s
```

`roles` contains OpenBao role names, not Kubernetes resource names. Each role must already exist before OpenBao accepts the configuration; the operator reports `ReferenceNotReady` and retries while its prerequisite is being created. Multiple resources must not manage the same mount's override list.

The role names in `spec.roles` remain the desired override list. If a role is deleted, OpenBao removes its override; if a role with the same name is recreated, reconciliation restores the override. To revoke that permission permanently, remove the name from `spec.roles` before deleting or recreating the role. Restrict both role management and override configuration to trusted administrators.

`allowAnyAddress: true` is required because the override bypasses **both allowed and excluded CIDRs**. This affects OTP credential issuance, not CA-signed SSH certificates. Restrict access to `ssh/creds/emergency-otp` with an OpenBao ACL policy; this setting does not grant permission to call that endpoint.

## Verify the override

With the `bao` CLI authenticated to the same OpenBao namespace:

```sh
bao read -field=roles ssh/config/zeroaddress
```

The result should include `emergency-otp`. Integration tests cover real OTP issuance outside allowed CIDRs and inside excluded CIDRs, in both root and child namespaces. They also check drift repair and unchanged-state reconciliation without additional writes.

## Restore the role's CIDR restrictions

The example explicitly selects `deletionPolicy: Delete`. Remove the override resource first:

```sh
kubectl -n openbao-config delete sshzeroaddressconfigs.secrets.obco.dev/ssh-zero-address \
  --wait --timeout=120s
```

OpenBao no longer returns a configuration at `ssh/config/zeroaddress`, and the role's own CIDR restrictions apply again. The OTP role remains available. The example role uses the default `deletionPolicy: Orphan`, so deleting its Kubernetes resource also retains the role in OpenBao. To remove it, set the role's `deletionPolicy: Delete` before deleting its Kubernetes resource.

The default policy is `Orphan`: deleting a resource with that policy **leaves the remote override active**. Change it to `Delete` before deleting the Kubernetes resource if you want to remove the override. An empty `roles` list is rejected; it is not a reset operation.
