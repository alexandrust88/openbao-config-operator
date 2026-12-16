# Test LDAP access and credential rotation in kind

Run from the repository root with Docker and the [local lab prerequisites](../../../docs/tutorials/local-lab.md).

```sh
make lab-up
make lab-ldap
```

The lab adds the [LDAP auth plugin](https://github.com/openbao/openbao-plugins/releases/tag/auth-ldap-v0.2.0)
and [LDAP secrets plugin](https://github.com/openbao/openbao-plugins/releases/tag/secrets-ldap-v0.1.1)
to every OpenBao raft pod. It verifies the release archives against [plugins.sha256](plugins.sha256)
before extraction. The operator registers the resulting binaries through two `Plugin` resources.

The installer deploys one disposable OpenLDAP directory over LDAPS. It generates certificates
and credentials at runtime, then renders the following examples for the root namespace,
`lab-alpha` and `lab-beta`. The examples require those generated inputs.

- [Direct login](../../../examples/kind/ldap/simple/) maps LDAP groups to policies. A developer
  also receives a direct user policy and an additional group through `LDAPAuthUser`.
- [Temporary and static accounts](../../../examples/kind/ldap/advanced/) provisions leased
  accounts and rotates a separate backup account in each scope.
- [Keycloak federation](../../../examples/kind/ldap/oidc/) uses a read-only directory account
  to search the same users and groups.

## Expected access in each namespace

| Group | Issue temporary credentials | Read backup credentials | Rotate backup password |
| --- | --- | --- | --- |
| admin | Yes | Yes | Yes |
| subadmin | Yes | No | No |
| namespace-admin | No | Yes | No |
| developer | No | No | No |

The tests check allowed and denied reads, incorrect passwords and foreign groups. They bind
to OpenLDAP with issued credentials and verify that revocation and rotation invalidate old
passwords. Removing the alpha developer group mapping must remove its grant on the next login
while preserving the direct user grant. The test restores the mapping and checks access again.

This fixture tests OpenLDAP over LDAPS. It does not exercise Active Directory UPNs, RACF
or StartTLS negotiation. The directory uses ephemeral storage and a pinned legacy image
for this isolated lab only. Recreate the lab if the directory pod is replaced.

Delete the default disposable cluster when finished.

```sh
bin/kind delete cluster --name openbao-config-operator-lab
```
