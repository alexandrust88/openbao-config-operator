#!/usr/bin/env bash
set -euo pipefail
# Compare selected fields exactly, including array cardinality. A missing field must fail.
e2e-bao "$REMOTE" read -format=json "$TARGET" | jq -e --argjson expected "$EXPECTED" '
  .data as $data | $expected | to_entries |
  all(.[]; .key as $k | ($data | has($k)) and
    ($data[$k] == .value or (.value == [] and $data[$k] == null)))
' >/dev/null
