# repository inventory

Run `make inventory` at the repository root to print a JSON index. Use
`make inventory | jq '.tools'` to see the shared version and checksum pins.
Use `make inventory | jq '.variables.KIND_NODE_IMAGE'` to find definitions.

| Source | Change here |
| --- | --- |
| `tools.mk` | Build tools, platform checksums, kind node and BuildKit images used by Make, labs and releases |
| `quality.pins` | Linux chart and release scanners, including the shared Trivy archive |
| `releases.json` | Public release fixture, immutable source commit and image digest for verification, GUAC and admission |
| `.github/actions/setup-cosign/action.yml` | Cosign installer SHA and version used by release, verification and Pages |

To rotate the fixture, add a release record with the verified commit, image digest and amd64 SPDX checksum,
change `fixture`, and update the two standalone admission policies in `config/admission/`.
Keep the historical record. Only the original tag and commit qualify for legacy evidence.
Leave `legacyEvidence` unset for new releases. Scheduled scans select published releases
independently of the fixture.

The index also lists SHA-pinned actions, digest-pinned images and uppercase variable
definitions in tracked workflow, manifest, shell, Dockerfile and Make sources.
The `environment` section locates literal Go and Python environment lookups
and uppercase shell parameter expansions. GitHub variable and secret references
are listed by name. The index never resolves
credentials or evaluates shell expressions. Generated CRD schemas are excluded.
Keep native dependency declarations in their own manifests so package managers can
update them. Run `python3 -m unittest discover -s hack/release` after changing pins.
