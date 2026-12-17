---
title: Test OpenBao LDAP, FreeIPA, PKI, Transit and audit devices on kind
description: "Check directory login, group policies, LDAP credential rotation and certificate issuance with OpenBao Config Operator in disposable Kubernetes clusters."
---

# Test OpenBao LDAP, FreeIPA, PKI, Transit and audit devices on kind

Use these profiles to see what a person can do after login or which certificates
an application can obtain. The profiles share the operator and a three-node OpenBao
Raft cluster using TLS. The YAML lives under [examples/kind](../../../examples/kind/README.md).

## Run in GitHub Actions

[Choose a profile](../../tutorials/local-lab.md#choose-a-scenario) in **Actions → integration lab → Run workflow**.
To run these profiles together with the [Flux application checks](../../tutorials/local-lab.md#test-applications-with-flux),
dispatch the full suite from a pushed branch.

```bash
gh workflow run lab.yml --ref "$(git branch --show-current)" -f profile=all
```

The **shared kind lab** job builds one cluster. When both PKI and FreeIPA are selected,
the rootless FreeIPA server starts while the PKI checks run. FreeIPA tests wait for
setup to succeed. Plugin changes and operator scenarios still run in sequence.
Check the profile results and the field tables for `ldap`, `groups` and `pki` in the summary.
Pull requests select affected profiles. The nightly run includes every profile.

## When two resources claim one OpenBao path

Run `ownership` to follow [two PasswordPolicy objects](../../../examples/kind/ownership/password-policy.yaml)
through two connections to the same server. They use the same randomized policy name
in root, `lab-ownership-alpha` and `lab-ownership-beta`. Each namespace has a different policy body.

| Action | Expected result |
| --- | --- |
| Create the owner, then the contender | The contender reports `Conflict`. OpenBao still returns the owner's policy. |
| Write a third policy directly to OpenBao while the contender waits | The original owner repairs the drift within two minutes. The contender stays in conflict. |
| Delete the contender with `deletionPolicy: Delete` | It never acquired the path, so the owner's policy survives. |
| Delete the root owner with `Orphan` | The policy remains readable. A `Create` claimant reports `Conflict` and leaves the orphan intact even on deletion. A new `CreateOrAdopt` claimant takes over. |
| Orphan a child owner while a contender waits | The same Kubernetes UID acquires the policy and reconciles its own content. |
| Delete the new owner with `Delete` | The path returns HTTP 404. Policies in the remaining namespaces are unchanged. |

### Concurrent creation

The profile also submits both resources concurrently, without waiting for either
to become Ready. Both use `creationPolicy: Create` and `deletionPolicy: Delete`
against a fresh policy name. Each namespace must independently reach this state.

| Resource | Current conditions | Remote effect |
| --- | --- | --- |
| Owner | `Ready=True`, `Synced=True`, `status.acquired=Created` | OpenBao returns this resource’s exact policy text. |
| Other claimant | `Ready=False`, `Synced=False`, both with reason `Conflict` | No ownership claim. Changing its policy or deleting it must leave the owner’s policy intact. |

The profile reads both statuses in one Kubernetes list and checks the actual OpenBao
policy after each change. Deleting the winner last must remove the policy.
Use the [conflict troubleshooting guide](../../operate/troubleshooting.md#two-resources-report-the-same-openbao-target)
to identify the owner. Never rely on manifest order to select it.

## Large OIDC groups and permission changes

The `groups` profile uses Keycloak to sign in one user per namespace in root,
`lab-alpha` and `lab-beta`. The [identity manifests](../../../examples/kind/groups/membership.yaml)
map 300 external groups per user to one internal parent through a label selector.
The profile compares every group ID and the entity ID with OpenBao. It checks writes
granted by the first, middle and last group and the inherited policy. A foreign
user must fail the role binding.

The profile changes the policy of group 300, then checks two ways to remove access.

1. Delete the [membership](../../../examples/kind/groups/membership.yaml) linking
   the 300 external groups to the internal parent. Fresh logins must retain all
   300 direct memberships and lose the inherited write permission. Recreating
   the membership must restore that permission.
2. Remove the user from group 300 in Keycloak. The original role must reject
   a fresh login. The remaining role must return 299 direct memberships and
   no permission from group 300.

The separate `zitadel` profile demotes an administrator to reader in each namespace.
It checks the admin denial and reader access in fresh browser sessions, restores
the grant and checks admin access again. These tests do not establish that
already issued tokens are revoked.

## LDAP and browser login

The harness registers both LDAP plugins through `Plugin` and mounts them with
`AuthMount` and `SecretsMount`. OpenBao and Keycloak use a read-only search account
over LDAPS. The LDAP secrets engine has a separate account that can change the
disposable directory. For a local run, use a fresh cluster because this profile owns the Keycloak realm.

1. [Direct login](../../../examples/kind/ldap/simple/auth.yaml) sets search bases,
   user and group filters, TLS and token options. [Group mappings](../../../examples/kind/ldap/simple/groups.yaml)
   assign policies through `LDAPAuthGroup` and `LDAPAuthUser`.
2. [Credential roles](../../../examples/kind/ldap/advanced/roles.yaml) define the LDIF for a
   temporary user and a separate, persistent backup account. Check the bind before and
   after lease revocation or password rotation.
3. [OIDC login](../../../examples/kind/ldap/oidc/admin.yaml) follows the same users through
   Keycloak. A browser completes the authorization code flow. The operator binds a
   `JWTAuthRole` to a tenant-specific group claim and maps the group alias to an external
   identity group. An internal parent group grants shared read access.

The test repeats these roles in root, `lab-alpha` and `lab-beta`. Role names describe
permissions on lab paths only. Even the admin receives a scoped token.

| Role | Direct LDAP credential access | OIDC write access |
| --- | --- | --- |
| Admin | Issue temporary credentials, read and rotate the backup credential | Platform, release and app |
| Subadmin | Issue temporary credentials | Release and app |
| Namespace admin | Read the backup credential | App |
| Developer | No credential access | Read only |

The browser checks include a developer requesting the admin role and a developer
from another tenant. Both must fail. If login fails, check the directory rollout,
the trust chain and the tenant prefix on the group before inspecting policies.
The lab uses OpenLDAP. Active Directory and its UPN behavior require separate testing.

## Follow an identity from login to certificate encryption

The `ldap` and `freeipa` profiles use the same OpenBao paths in three namespaces.
The harness checks different outcomes for the same operation as the signed-in user changes.

1. An admin and a developer each write and read a private KV marker. The
   [internal group policy](../../../examples/kind/ldap/simple/identity.yaml) resolves the LDAP
   mount accessor through `accessorRefs`. It grants one folder by alias name and a
   second by entity ID. The developer must receive HTTP 403 for reads and writes to both
   admin folders. A foreign directory user can bind but must have no personal
   folder access in that namespace.
   The OpenLDAP profile also reads the first marker through a browser session using
   the mapped `ldap_uid` claim, then tries another user's marker.
2. The admin submits a locally generated CSR to the
   [tenant CA](../../../examples/kind/combined/pki/alpha.yaml). The workload role
   accepts the tenant hostname. The identity role expands `{{identity.entity.id}}`
   into the permitted domain. Another identity's name must fail. OpenSSL checks
   the issuer, hostname and CSR public key. Neither of the other CAs may verify the leaf.
3. The admin encrypts the public certificate with the
   [Transit key](../../../examples/kind/combined/transit/workload.yaml), rotates the key,
   rewraps the ciphertext and decrypts both versions. The harness raises
   `TransitKey.spec.minDecryptionVersion` to the new key version. One batch
   decrypt must return HTTP 207 with a version rejection for the old ciphertext
   and the original certificate for the rewrapped ciphertext. The lab restores
   the floor to version 1 and verifies recovery. Both other tenants must reject
   the original ciphertext even with permission to decrypt against their own keys.
   The developer cannot sign or decrypt. The admin cannot export the key.

The [FreeIPA profile](../../../examples/kind/freeipa/auth.yaml) runs a separate
directory in rootless Podman on the Linux runner. A Kubernetes Service exposes
LDAPS to the kind cluster. The lab tests 12 users against `team-*` groups in
FreeIPA's accounts subtree. Keycloak federation and LDAP account lifecycle tests
run in the OpenLDAP profile. The FreeIPA profile does not test Kerberos tickets.

## Audit device lifecycle

The `audit` profile uses two file devices in the active pod. An admission dry run
must reject a child namespace. The profile compares the device descriptions, options
and locality with the manifests and checks mode `0600` on each log file inside
the pod. It compares each device's `sys/audit-hash` result against a KV write
and read with matching request IDs. Both devices must
produce different HMACs. A plaintext marker or a missing request or response fails
the profile. The filter runs inside the pod so audit records stay out of artifacts.

- Deleting the [simple Audit](../../../examples/kind/audit/simple/file.yaml)
  with `Orphan` must leave the device logging.
- Deleting the [advanced Audit](../../../examples/kind/audit/advanced/guarded.yaml)
  must report `DeleteGuarded` and keep logging until the destructive annotation
  is set. After approval, only the orphan may record the next probe.

The test removes the orphan at the end. Use these ephemeral sinks only in the lab.

## PKI from one issuer to a chain

1. Start with the [simple role](../../../examples/kind/pki/simple/03-role.yaml).
   The test requests a leaf, verifies its name and lifetime, tries a forbidden
   hostname, then checks deletion in OpenBao.
2. Follow the numbered advanced manifests from [mounts](../../../examples/kind/pki/advanced/01-mounts.yaml)
   to [the intermediate](../../../examples/kind/pki/advanced/05-intermediate.yaml).
   The test compares key and issuer IDs with OpenBao, checks the default key and
   issuer, and verifies the certificate chain with OpenSSL.
3. Compare the regular role with the [CEL role](../../../examples/kind/pki/advanced/08-cel-role.yaml).
   Try a different name or a longer lifetime and inspect the rejection.
   The advanced scenario runs in root, `lab-pki` and `lab-pki-2` with independent CAs.
   It also checks that an orphaned role remains in OpenBao and can be adopted again.

The [key transfer scenario](../../../examples/kind/pki/key-transfer/02-transfer-exported-pkikey.yaml)
uses disposable keys only. It exports key material into operator-owned Kubernetes Secrets,
imports a key on a separate mount and compares public keys. It tests allowed and denied
IP subject alternative names. Keep these export settings out of production CA configurations.

After cert-manager replaces a deleted TLS Secret, the profile revokes the previous
leaf by serial number in its own namespace. It fetches a fresh CRL from each
intermediate CA. OpenSSL must reject the old leaf as revoked and accept the
replacement with its own CRL. The six combinations with a different namespace's
CRL must fail.

For cert-manager renewal, trust-manager, ACME and OCSP checks, see the
[local lab](../../tutorials/local-lab.md). External signing keys run separately in
the [crypto lab](crypto-lab.md).

## Read the field report

The final check requires a current `Ready=True` and `Synced=True` for each selected
kind in every expected OpenBao namespace. It compares live specs to the checked-in
CRD schema, counting nested fields once per kind across namespaces. Defaulted values
count. Missing LDAP and PKI fields fail the profile except for Active Directory
`upnDomain` and the external key references covered by the HSM profiles. The LDAP and groups profiles also require both JWT kinds in each scope.
The groups profile requires the five identity kinds and ACLPolicy in all three scopes.
Field counts for JWT, identity and ACLPolicy are informational. The report lists absent fields and omits values. A field appearing in the report
does not establish that every value or combination works. Use the login, access,
credential and certificate assertions for behavioral evidence.

## Reproduce locally

Follow the [local prerequisites](../../tutorials/local-lab.md). Run `make lab-up`,
then choose one of `make lab-groups`, `make lab-zitadel`, `make lab-ownership`,
`make lab-ldap`, `make lab-pki`, `make lab-audit` or
`make lab-freeipa`. The last requires Linux, rootless Podman and a Docker kind bridge.
Run `hack/lab/freeipa/down.sh` before deleting that cluster, including after a failure. Inspect the resources with the lab kubeconfig.

```bash
kubectl --kubeconfig .tmp/lab/openbao-config-operator-lab/kubeconfig -n obco-lab get obco
```

The lab generates credentials and keys at runtime. Keep its state private.
When finished, run `bin/kind delete cluster --name openbao-config-operator-lab`.
