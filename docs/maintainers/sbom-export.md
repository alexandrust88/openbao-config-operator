---
description: "Verify released OpenBao Config Operator SBOMs and optionally submit them to your Dependency-Track or GUAC deployment."
---

# Verify and export release SBOMs

The **verify-release** workflow checks every new release and runs daily on the latest patch of
each of the two newest stable minor versions. It verifies the immutable release, signed checksums,
provenance, chart, container images and OCM component, then rescans the two platform SBOMs
with Trivy and Grype. Conforma checks the release against the signature policy. A scheduled failure opens or updates the workflow's failure issue.

Export is optional and manual. Choose one release and one destination per run. You need a
compatible Dependency-Track API or GUAC GraphQL endpoint reachable over HTTPS from a
GitHub-hosted runner. Use your own trusted endpoint with authentication and no redirects.
Automatic verification sends no SBOMs to either service.

## Configure an environment

In GitHub, create the `sbom-export` environment and restrict deployment to the `main`
branch only. Require a reviewer if appropriate. Set only the environment variable and secret
for the selected service.

| Service | Environment variable | Environment secret |
| --- | --- | --- |
| [Dependency-Track](https://docs.dependencytrack.org/usage/cicd/) | `DTRACK_URL` with the API server base URL, without `/api/v1/bom` | `DTRACK_API_KEY` with BOM upload and project creation permissions |
| [GUAC](https://docs.guac.sh/guac/ingesting-sboms/) | `GUAC_GQL_URL` with the full GraphQL URL, including `/query` | `GUAC_TOKEN` accepted by the gateway as a bearer token for ingestion |

Use a Dependency-Track version that accepts the CycloneDX schema in the release. Each SBOM
gets a separate project, such as `openbao-config-operator-sbom-arm64`, versioned by Git tag.
GUAC receives SPDX 2.3 through `guacone collect files`.

## Run and check the result

Choose **Actions → verify-release → Run workflow**, select `main` and enter a published
tag. Choose `dependency-track` or `guac`. The default `none` performs verification only.

```sh
gh workflow run verify-release.yml --ref main -f tag=v1.0.0 -f destination=guac
```

The export job runs only after verification and the vulnerability gate pass. It downloads
the selected SBOMs again and authenticates each one against the immutable release before
submitting it. Check the job log for each file. GUAC must report successful ingestion.
Dependency-Track queues imports asynchronously, so confirm component counts and analysis
status in each project after the queue drains.

To disable export, remove the environment secrets and revoke their credentials at the
destination. Release verification continues to run.
