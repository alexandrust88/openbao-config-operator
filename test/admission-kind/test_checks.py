"""Offline regression checks for Chainsaw's server-side admission probes."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class AdmissionTests(unittest.TestCase):
    def probe(self, mode, response, status, controller="kyverno"):
        with tempfile.TemporaryDirectory() as work:
            for cmd, body in {
                "kubectl": """
if [ "$1" = apply ]; then cat "$4" > "$WORK/applied"; exit; fi
echo "$RESPONSE"
exit "$STATUS"
""",
                "sleep": "exit 88",
            }.items():
                script = Path(work) / cmd
                script.write_text("#!/bin/sh\n" + body)
                script.chmod(0o700)
            result = subprocess.run(
                ["bash", HERE / "check.sh", mode], capture_output=True, timeout=5,
                env={
                    "PATH": work + os.pathsep + os.environ["PATH"],
                    "controller": controller,
                    "release": "signed", "other": "other", "image": "manager", "tag": "v1",
                    "policy": str(HERE.parents[1] / "config/admission" / (controller + ".yaml")),
                    "sbom": "missing sbom", "identity": "wrong identity",
                    "provenance": "missing provenance", "unmatched": "unmatched",
                    "WORK": work, "STATUS": str(status), "RESPONSE": response,
                },
            )
            return result.returncode, (Path(work) / "applied").read_text()

    def test_denial_requires_specific_policy_and_working_webhook(self):
        for response in ("denied the request: unrelated", "missing sbom",
                         "denied the request: missing sbom: connection refused"):
            self.assertEqual(self.probe("sbom", response, 1)[0], 88)
        self.assertEqual(self.probe("sbom", "denied the request: missing sbom", 0)[0], 88)

    def test_mutations_change_both_controller_policies(self):
        for controller in ("kyverno", "sigstore"):
            for mode, reason, marker in (
                ("sbom", "missing sbom", "example.invalid/missing-sbom"),
                ("provenance", "missing provenance", "example.invalid/missing-provenance"),
                ("identity", "wrong identity", "/other.yml@"),
            ):
                with self.subTest(controller=controller, mode=mode):
                    status, policy = self.probe(mode, "denied the request: " + reason, 1, controller)
                    self.assertEqual(status, 0)
                    self.assertIn(marker, policy)

    def test_positive_control_rejects_replaced_images(self):
        pod = '{"kind":"Pod","metadata":{"namespace":"obco-system"},"spec":{"containers":[{"image":"signed"}]}}'
        self.assertEqual(self.probe("allow", pod, 0)[0], 0)
        self.assertEqual(self.probe("allow", pod.replace("signed", "other"), 0)[0], 88)
