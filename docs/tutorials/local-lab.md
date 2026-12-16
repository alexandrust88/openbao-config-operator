---
title: Run OpenBao Config Operator integration tests on kind
description: "Choose a GitHub Actions or local kind profile for Keycloak, LDAP, FreeIPA, tenant PKI, Transit, audit, resource ownership, ESO or dynamic database credentials."
---

# Run OpenBao Config Operator integration tests on kind

Choose one scenario to see what the operator configures and what an application
or a signed-in user can do. Each profile starts from a three-node OpenBao cluster
with TLS and Raft storage. The operator runs from the source revision under test.

## Run one profile in GitHub Actions

Open **Actions → integration lab → Run workflow** and select a branch and profile.
Choose `ownership` to test two resources competing for the same OpenBao policy.
The default `all` runs every profile on a separate runner, with up to three in parallel.

From a checkout of a pushed branch, the equivalent single-profile command is

```bash
ref=$(git branch --show-current)
gh workflow run lab.yml --ref "$ref" -f profile=ownership
gh run list --workflow lab.yml --branch "$ref" --limit 5
```

Open the matching run and check the assertions in the selected job. The workflow
retains the profile log for seven days as `lab-<profile>-results` when available.
The `ldap`, `groups` and `pki` jobs also list fields found on reconciled objects.
See [how to read the field report](../project/labs/ldap-pki.md#read-the-field-report).

## Choose a scenario

| Actions profile | Local command after setup | What the job checks |
| --- | --- | --- |
| `identity` | `make lab-identity` | Keycloak browser login, JWT verification and tenant permissions |
| `groups` | `make lab-groups` | [300 direct memberships per person](../project/labs/ldap-pki.md#large-oidc-groups-and-permission-changes), inherited access and fresh login after removal |
| `authentik` | `make lab-authentik` | [Authentik user and machine access](../how-to/authentik-lab.md) |
| `zitadel` | `make lab-zitadel` | [ZITADEL login](../how-to/zitadel-lab.md), admin demotion and restoration |
| `ldap` | `make lab-ldap` | [OpenLDAP login](../project/labs/ldap-pki.md#ldap-and-browser-login), dynamic accounts, rotation and Keycloak federation |
| `freeipa` | `make lab-freeipa` | [FreeIPA over LDAPS](../project/labs/ldap-pki.md#follow-an-identity-from-login-to-certificate-encryption), personal folders, tenant certificates and Transit |
| `ownership` | `make lab-ownership` | [Conflict, drift repair and adoption](../project/labs/ldap-pki.md#when-two-resources-claim-one-openbao-path) across two connections |
| `audit` | `make lab-audit` | [Audit device lifecycle](../project/labs/ldap-pki.md#audit-device-lifecycle), file permissions, HMACs and guarded deletion |
| `pki` | `make lab-pki` | [Issuance and revocation](../project/labs/ldap-pki.md#pki-from-one-issuer-to-a-chain) in root and two child namespaces |
| `transit` | `make lab-transit` | [Application encryption](../project/labs/application-labs.md), rewrap and key migration |
| `eso` | `hack/lab/identity-up.sh && make lab-eso` | [Credential projection](../project/labs/application-labs.md), rotation and recovery |
| `rabbitmq` | `make lab-rabbitmq` | [RabbitMQ credentials](../project/labs/coverage-gaps.md#rabbitmq-lease-lifecycle), topic permissions and lease revocation |
| `db-<provider>` | `make lab-database DATABASE_PROFILE=postgresql` | [Database login, lease renewal and revocation](../project/labs/database-lab.md) |

For a database, replace `<provider>` and the local profile value with `postgresql`,
`mysql`, `mariadb`, `cassandra`, `influxdb` or `valkey`. For hosted Okta or Auth0
use the separate [SaaS identity lab](../guides/saas-identity-lab.md).

## Prerequisites

For a local run, use a clone of this repository and run the commands from its root.
Install Docker, kubectl, Make, Go, Python 3 and OpenSSL. Browser profiles also need
Node.js and npm for the locked Playwright package. The Make targets fetch the
pinned kind, Helm and yq binaries as needed. FreeIPA requires Linux, rootless
Podman and a Docker kind bridge.

## Run locally

Use a fresh disposable cluster per profile. The launcher can reuse a cluster with
the same name, including add-ons from an earlier run. Check the name before
starting. The following example runs the ownership scenario.

```bash
export LAB_CONTEXT=kind-openbao-config-operator-lab
make lab-up
make lab-ownership
kubectl --kubeconfig "$PWD/.tmp/lab/${LAB_CONTEXT#kind-}/kubeconfig" -n obco-lab get obco
```

Expect a successful handoff in root and both child namespaces. The test removes
its password policies and child namespaces on success. Use the job log to see
the intermediate conflicts. For another scenario, replace `make lab-ownership`
with the command in the table.

The lab writes a separate kubeconfig under `.tmp/lab/` by default. To add
PostgreSQL at bootstrap, use `LAB_PROFILE=postgres make lab-up`. PostgreSQL is
a database secrets target. OpenBao still stores data in Raft. To override
operator Helm values, use `hack/lab/up.sh postgres -f hack/lab/profiles/operator-single.yaml`.

## Inspect Keycloak access { #test-keycloak-users-and-machines }

The `identity` profile covers root plus tenants `lab-alpha` and `lab-beta`, with editors, viewers and a machine client. Group claims map through `IdentityGroupAlias` to external OpenBao groups. Check allowed reads, viewer write rejection, inherited shared reads, forbidden paths and cross-tenant rejection.

| Mode | Operator configuration | Login |
| --- | --- | --- |
| Browser OIDC | `JWTAuthConfig.oidcDiscoveryURL`, `oidcClientID`, `oidcClientSecretSecretRef` | Authorization code through the Keycloak form |
| JWT with discovery | `JWTAuthConfig.oidcDiscoveryURL`, `boundIssuer` | Keycloak-issued JWT submitted to OpenBao |
| JWT with JWKS | `JWTAuthConfig.jwksURL`, `boundIssuer` | Same JWT verified through the realm JWKS |

Keycloak uses HTTP inside the kind network; OpenBao API calls use HTTPS with the lab CA. Do not expose this lab or reuse its credentials elsewhere.

## Check certificate isolation

The PKI profile creates separate root and child-namespace certificate authorities and restricted
Kubernetes authentication roles. cert-manager issues certificates in `obco-lab-pki-root`,
`obco-lab-pki-child` and `obco-lab-pki-child2`. Checks verify the independent issuer chain, DNS names, key match, wrong-audience
rejection and cross-tenant denial. Explicit renewal and TLS Secret deletion must each produce a new
certificate and private key. The lab then revokes the superseded certificate in each
OpenBao namespace. OpenSSL must reject it as revoked, accept the replacement with
the local certificate revocation list (CRL) and reject both foreign CRLs.

Additional probes exercise trust-manager CA overlap and retirement with TLS handshakes, lego HTTP-01
issuance against OpenBao, signed OCSP status checks, and an OpenBao intermediate
signed by the step CLI in a Kubernetes Job. These additional probes run in root.
Cert-manager issuance, authentication and CRL checks run in root and both children. Renewal is explicitly triggered,
rather than waiting for the scheduler. No lab CA is installed in your workstation's trust store.

To run these checks without local containers, use the [GitHub Actions crypto lab](../project/labs/crypto-lab.md).
It also provides BouncyHSM, SoftHSM and NetHSM external-key profiles.

## Add a real external plugin { #add-a-real-external-plugin }

Run `make lab-ldap` after `make lab-up` on a fresh cluster. This profile owns its Keycloak
realm, so keep it separate from `make lab-identity`. It installs the LDAP authentication and
secrets plugins and checks direct login, credential rotation and LDAP-backed browser login.
See [LDAP, OIDC and PKI on kind](../project/labs/ldap-pki.md) for role mappings and field reports.

## Clean up { #remove-the-lab }

For FreeIPA, run `hack/lab/freeipa/down.sh` first, even after a failure.
Delete only the cluster you created for this lab.

```bash
bin/kind delete cluster --name openbao-config-operator-lab
```

If you changed `LAB_CONTEXT`, use its name without the `kind-` prefix.
Deleting the cluster removes Kubernetes resources and Raft volumes. Keep the
remaining files in the ignored `.tmp/lab/` directory private.
