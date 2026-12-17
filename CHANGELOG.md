# Changelog

All notable changes to this project are listed here. Versions follow [Semantic Versioning](https://semver.org).
The API is `v1alpha1`: fields can still change in a minor release under the
[deprecation policy](docs/reference/compatibility.md#deprecation-policy), and the release notes say so. Each version
links to its GitHub release, which lists the published artefacts, their digests and the merged pull requests.

Once the release-please GitHub App is configured, [release-please](https://github.com/googleapis/release-please)
writes new entries from the conventional-commit titles of merged pull requests. Do not edit released entries. The
process is in [docs/maintainers/release-process.md](docs/maintainers/release-process.md).

## [1.1.0](https://github.com/alexandrust88/openbao-config-operator/releases/tag/v1.1.0) (2026-12-17)

### Features

- Use `SSHZeroAddressConfig` to allow selected SSH roles to issue credentials for any
  IP address. This bypasses the role's address restrictions and requires explicit
  consent through `allowAnyAddress`.
- Supply the Kubernetes API CA to `KubernetesAuthConfig` and `KubernetesSecretsConfig`
  through `kubernetesCACertFrom`. Reference a ConfigMap or Secret in the same
  namespace, or keep the existing inline `kubernetesCACert` field.
- Inspect namespace lock and deletion state in `BaoNamespace`, version information
  in `KVSecretMetadata` and the applied CRL fingerprint in `CertAuthCRL`.

### Documentation and verification

- Search the CRD reference by kind or field path, inspect validation rules and
  compare the published schema with the one installed in a cluster.
- Expanded regression coverage for ownership, deletion, identity, PKI and GitOps.

### Upgrade

Upgrade the CRDs with the controller before using the new fields. If you manage
CRDs separately from Helm, apply the release's `crds.yaml` first.

## [1.0.0](https://github.com/alexandrust88/openbao-config-operator/releases/tag/v1.0.0) (2026-11-18)

First release: 1.0.0. Earlier pre-releases (0.1.x–0.5.0) were withdrawn.
