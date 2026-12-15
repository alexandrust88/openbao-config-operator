# CRD field evidence ledger

`spec-fields.csv` records every generated CRD spec leaf, including plugin-gated kinds,
shared controls and `openbaoNamespace`. It is an inventory of evidence links, not a live
coverage percentage. `unknown` means no assertion has been catalogued; it does not mean
that the implementation or its tests are missing.

Run the gate from the repository root:

```sh
go test ./test/coverageevidence -count=1 -v
```

The gate also runs with ordinary `go test ./...`. It rejects missing, stale or duplicate
field rows, unsupported evidence classifications, missing explanations and broken source
or Go test-function references. Fixture rows must contain the leaf in a YAML document
with the matching kind and API version. It does not execute the linked integration tests or prove
that their assertions are sufficient. Review each evidence change and run its named suite.

After regenerating CRDs, add new leaves as explicit unknowns while preserving reviewed rows:

```sh
UPDATE_COVERAGE_EVIDENCE=1 go test ./test/coverageevidence -run '^TestSpecFieldEvidence$' -count=1
```

Remove stale rows explicitly after reviewing the schema change; the update command refuses
to discard them. Review the CSV diff before including it in a change. Do not enable the
update environment variable in CI: CI must detect inventory drift, not repair it.

## Evidence classifications

| Class | What the row establishes | What it does not establish |
| --- | --- | --- |
| `unknown` | The leaf exists in the schema | Any assertion or implementation mapping |
| `fixture` | A reviewed fixture contains the field | Transmission, reconciliation or behaviour |
| `adapter-test` | A Go unit test asserts the adapter payload | OpenBao acceptance or live behaviour |
| `readiness` | A named check observes the containing object Ready | Independent correctness of this leaf |
| `readback-test` | A named test independently reads and asserts the remote value | A successful run, all values, or functional effect |
| `behavior-test` | A named test asserts the field's functional effect | A successful run or exhaustive combinations |
| `admission-test` | A named test asserts acceptance/rejection by the schema | A remote setting or live OpenBao behaviour |

For every non-unknown row supply a repository-relative `reference`, a precise `assertion`
and a `limitation`. Test classifications require `path/to/file_test.go#TestFunction` or
`path/to/file_test.go#It:exact literal title`. The gate checks the named function or
an actual `It` call whose first argument is that exact string literal. Computed titles
are not accepted. The cited test file must also name the field's last path segment
(case-insensitive) as a complete identifier or token in a string literal; identifier substrings and comments do not count. This check is
file-wide, so it does not prove that the named function asserts the field, and short
segments such as `key` or `type` match almost any file. References must point to durable
source files, not ignored `.tmp` run artefacts. Catalogued assertions are a reviewed subset; full live-kit YAML
supplies fixture-only evidence for other leaves. Unknown rows remain explicit work to
inventory, not fabricated proof. The gate prints current classification totals.
Record successful runs, versions, authentication and namespace profiles separately
in CI artefacts. A passing ledger check must never be reported as passing live tests.

## Counting rules and limits

Rows are keyed by API group/version, kind and spec path. Nested objects are expanded;
arrays of objects use `[]`. Maps and scalar arrays each count as one leaf. All CRD
versions are inventoried. Status and metadata are excluded. A leaf row does not enumerate
all enum values, one-of combinations, omission/reset cases, invalid inputs or lifecycle
transitions. Existing live-kit fixture coverage and lifecycle suites remain separate.

Schema changes to an existing leaf's meaning, defaults or constraints require human
review even if its path is unchanged. This gate detects path drift and broken references;
it cannot determine whether an assertion still proves the intended contract.
