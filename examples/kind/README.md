# OpenBao operator labs on kind

To run in GitHub Actions, [choose a profile](../../docs/tutorials/local-lab.md#choose-a-scenario)
in **Actions → integration lab**. To run locally, start from the repository root
with `make lab-up`. Choose **one** profile per fresh cluster.
The harness supplies the lab connection, TLS material, plugin checksums, namespace names
and temporary credentials. Applying the whole directory with kubectl would skip those steps.

| Run | Manifests | What to follow |
| --- | --- | --- |
| `make lab-groups` | [Keycloak and identity](groups/) | 300 groups, removal and restoration of inherited access, then 299 direct memberships |
| `make lab-rabbitmq` | [RabbitMQ workload](rabbitmq/) | Topic permissions, lease renewal and independent account revocation in root and two child namespaces |
| `make lab-ownership` | [Duplicate policies](ownership/) | Conflict, drift repair, orphan adoption and deletion across two connections |
| `make lab-ldap` | [LDAP login](ldap/simple/), [credentials](ldap/advanced/), [OIDC](ldap/oidc/) | Directory group → login → effective policy → allowed and denied operations |
| `make lab-freeipa` | [FreeIPA](freeipa/) | LDAPS group mapping and role boundaries on a Linux runner |
| Both directory profiles | [Tenant PKI](combined/pki/), [Transit](combined/transit/) | Identity-bound CSR signing, key rotation, mixed-version batch decryption and tenant isolation |
| `make lab-audit` | [Orphan](audit/simple/), [guarded deletion](audit/advanced/) | File permissions, per-device HMACs and event delivery after deletion |
| `make lab-pki` | [Single CA](pki/simple/), [intermediate CA](pki/advanced/), [key transfer](pki/key-transfer/) | Certificate issuance, renewal, recovery and signed revocation lists in three namespaces |

The LDAP, groups and PKI profiles print a live field inventory. For FreeIPA, run
`hack/lab/freeipa/down.sh` first to remove the Podman container. Delete the cluster with
`bin/kind delete cluster --name openbao-config-operator-lab` before changing profiles.
The [lab guide](../../docs/project/labs/ldap-pki.md) covers GitHub Actions and how to read the results.
