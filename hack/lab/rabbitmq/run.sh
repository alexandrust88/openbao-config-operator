#!/usr/bin/env bash
set -euo pipefail

venv=$(mktemp -d)
trap 'rm -rf "$venv"' EXIT
python3 -m venv "$venv"
"$venv/bin/python" -m pip install --require-hashes --only-binary=:all: --no-deps -r hack/lab/rabbitmq/requirements.txt
"$venv/bin/python" -B hack/lab/rabbitmq/exercise.py
