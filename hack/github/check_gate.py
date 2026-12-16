"""Check the direct dependencies of a pull request gate."""

import json
import os
import sys

GATES = {
    "quality": ("lint", "verify-generated", "api-coverage"),
    "tests": ("test", "integration"),
    "regression": ("namespaces", "livekit", "saas-browser-harness"),
    "helm": ("manifests",),
    "docs": ("docs-examples",),
    "security": ("govulncheck",),
    "workflows": ("actionlint", "zizmor", "pinact", "poutine", "renovate-config"),
    "policy": (),
}


def check(gate, needs):
    jobs = GATES[gate]
    if set(needs) != {"scope", *jobs}:
        raise ValueError(f"{gate} gate dependencies differ from its declared jobs")
    if needs["scope"]["result"] != "success":
        raise ValueError("scope did not succeed")
    selected = json.loads(needs["scope"]["outputs"]["jobs"])
    if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
        raise ValueError("scope must output an array of job names")
    for job in jobs:
        result = needs[job]["result"]
        if result == "skipped" and job != "integration" and job not in selected:
            continue
        if result != "success":
            raise ValueError(f"{job} did not succeed")


if __name__ == "__main__":
    try:
        check(sys.argv[1], json.loads(os.environ["NEEDS_JSON"]))
    except (KeyError, TypeError, ValueError) as error:
        sys.exit(f"Gate failed: {error}")
