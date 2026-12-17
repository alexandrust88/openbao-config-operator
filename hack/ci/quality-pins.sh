#!/usr/bin/env bash
# Read pins as data. A second assignment to a read-only pin fails the job.
while IFS= read -r pin || [[ -n $pin ]]; do
  case $pin in
    ''|'#'*) continue ;;
  esac
  if [[ ! $pin =~ ^[A-Z][A-Z_]*_(VERSION=v[0-9]+\.[0-9]+\.[0-9]+|SHA256=[a-f0-9]{64})$ ]]; then
    echo "invalid scanner pin in inventory/quality.pins" >&2
    return 1
  fi
  readonly "$pin" || return 1
done < inventory/quality.pins
unset pin
