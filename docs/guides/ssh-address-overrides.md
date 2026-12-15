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

`roles` contains OpenBao role names, not Kubernetes resource names. OpenBao accepts the configuration only when every listed role exists. Until then the operator reports `ReferenceNotReady` and retries, so the resource becomes Ready once the roles are created. Multiple resources must not manage the same mount's override list.

The operator records `status.grantedGeneration` as soon as OpenBao accepts the full list, even if the next read fails. When a role is deleted, OpenBao removes it from the override list. When the operator observes that removal, it refuses to add the role back, including a recreated role with the same name. With `Create` or `CreateOrAdopt`, this protection also applies when the entire `ssh/config/zeroaddress` list is deleted. The resource reports `ReferenceNotReady` naming the role, and `status.grantedGeneration` stays at the generation that granted it.

To grant the role again, make a spec change that increases `metadata.generation`. To clear the condition without granting it, remove the name from `spec.roles`. If it is the only listed role, delete the resource instead, because `roles` needs at least one entry.

With `creationPolicy: Adopt`, deleting the entire remote configuration is different from OpenBao retaining an empty role list: the resource reports `NotFound` until the remote configuration is recreated outside this resource. A spec change does not override the adoption policy.

Removal followed by an out-of-band re-grant entirely between observations is not detected. The protection holds only while the granted generation is current: any spec change, including one unrelated to `roles`, or a resource restored without its status, writes the full list again. Roles added to the list outside the spec are still removed. Restrict both role management and override configuration to trusted administrators.

`allowAnyAddress: true` is required because the override bypasses **both allowed and excluded CIDRs**. This affects OTP credential issuance, not CA-signed SSH certificates. Restrict access to `ssh/creds/emergency-otp` with an OpenBao ACL policy; this setting does not grant permission to call that endpoint.

## Verify the override

With the `bao` CLI authenticated to the same OpenBao namespace:

```sh
bao read -field=roles ssh/config/zeroaddress
```

The result should include `emergency-otp`. Integration tests cover real OTP issuance outside allowed CIDRs and inside excluded CIDRs, in both root and child namespaces. They also check that a resource created before its roles becomes Ready, that a deleted and recreated role is granted again only after a spec change, that the empty list OpenBao keeps after the last role is deleted does not block `creationPolicy: Create`, drift repair, and unchanged-state reconciliation without additional writes.

## Restore the role's CIDR restrictions

The example explicitly selects `deletionPolicy: Delete`. Remove the override resource first:

```sh
kubectl -n openbao-config delete sshzeroaddressconfigs.secrets.obco.dev/ssh-zero-address \
  --wait --timeout=120s
```

OpenBao no longer returns a configuration at `ssh/config/zeroaddress`, and the role's own CIDR restrictions apply again. The OTP role remains available. The example role uses the default `deletionPolicy: Orphan`, so deleting its Kubernetes resource also retains the role in OpenBao. To remove it, set the role's `deletionPolicy: Delete` before deleting its Kubernetes resource.

The default policy is `Orphan`: deleting a resource with that policy **leaves the remote override active**. Change it to `Delete` before deleting the Kubernetes resource if you want to remove the override. An empty `roles` list is rejected; it is not a reset operation.
