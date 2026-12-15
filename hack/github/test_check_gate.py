import json
import os
import subprocess
import unittest
from pathlib import Path

from check_gate import GATES, check


def dependencies(gate):
    return {
        "scope": {"result": "success", "outputs": {"jobs": json.dumps(GATES[gate])}},
        **{job: {"result": "success"} for job in GATES[gate]},
    }


class GateTests(unittest.TestCase):
    def test_require_success(self):
        for gate in GATES:
            needs = dependencies(gate)
            check(gate, needs)
            for job in needs:
                for result in ("skipped", "failure", "cancelled", "unknown"):
                    with self.subTest(gate=gate, job=job, result=result), self.assertRaises(ValueError):
                        check(gate, needs | {job: {"result": result}})
                with self.assertRaises(ValueError):
                    check(gate, {key: value for key, value in needs.items() if key != job})

    def test_scope_must_be_an_array_of_strings(self):
        for value in ("", "{}", "null", "[1]"):
            needs = dependencies("policy")
            needs["scope"]["outputs"]["jobs"] = value
            with self.assertRaises(ValueError):
                check("policy", needs)

    def test_out_of_scope_only_permits_skips(self):
        for gate, jobs in GATES.items():
            needs = dependencies(gate)
            needs["scope"]["outputs"]["jobs"] = "[]"
            for job in jobs:
                with self.subTest(gate=gate, job=job):
                    with self.assertRaises(ValueError):
                        check(gate, needs | {job: {"result": "failure"}})
                    skipped = needs | {job: {"result": "skipped"}}
                    if job == "integration":
                        with self.assertRaises(ValueError):
                            check(gate, skipped)
                    else:
                        check(gate, skipped)

    def test_migration_preserves_independent_checks(self):
        script = Path(__file__).with_name("apply-settings.sh")

        def contexts(mode):
            return set(subprocess.check_output(
                ["bash", script, "--print-checks"], env=dict(os.environ, CHECK_MODE=mode), text=True
            ).splitlines())

        legacy = contexts("legacy")
        gates = contexts("gates")
        self.assertEqual(contexts("both"), legacy | gates)
        self.assertEqual(legacy - gates, {job for jobs in GATES.values() for job in jobs})
        self.assertEqual(gates - legacy, {"gate / " + gate for gate in GATES})
        self.assertEqual(legacy & gates, {
            "e2e", "conformance", "analyze (go)", "analyze (actions)", "dependency-review",
            "gitleaks", "osv-scanner", "Conventional commit title", "pages",
        })
