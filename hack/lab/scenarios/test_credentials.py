"""Verify SSH certificates and fail closed on unrelated errors or replay acceptance."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import credentials as app


class CredentialsTests(unittest.TestCase):
    def test_scoped_manifests(self):
        root = app.lab.ROOT
        build = os.getenv("KUSTOMIZE", str(root / "bin/kustomize"))
        yaml = subprocess.check_output([build, "build", root / "gitops/scenarios/credentials"], text=True)
        items = json.loads(subprocess.check_output([os.getenv("YQ", str(root / "bin/yq")), "ea", "-o=json", "[.]"],
                                                    input=yaml, text=True))
        self.assertNotIn("Secret", [o["kind"] for o in items])
        for scope in app.SCOPES:
            specs = {o["kind"]: o["spec"] for o in items if o["metadata"]["name"] == "falcon-" + scope}
            self.assertEqual(specs["KubernetesAuthRole"]["boundServiceAccountNames"], ["falcon-" + scope])
            self.assertEqual(specs["KubernetesAuthConfig"]["kubernetesCACertFrom"]["configMapKeyRef"],
                             {"name": "kube-root-ca.crt", "key": "ca.crt"})
            self.assertEqual(specs["SSHRole"]["allowedUsers"], ["pilot"])
            self.assertFalse(specs["TOTPKey"]["generate"]["exported"])
            for spec in specs.values():
                self.assertEqual(spec.get("openbaoNamespace"), None if scope == "root" else "lab-talon")

    def test_real_openssh_certificate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            ca = path / "ca"
            app.keygen("-q", "-t", "ed25519", "-N", "", "-f", str(ca))
            authority = ca.with_suffix(".pub").read_text()
            key = app.public_key()
            (path / "pilot.pub").write_text(key)
            app.keygen("-q", "-s", str(ca), "-I", "test", "-n", "pilot", "-V", "+2m", str(path / "pilot.pub"))
            cert = (path / "pilot-cert.pub").read_text()
            app.inspect_certificate(cert, authority, key)
            with self.assertRaisesRegex(RuntimeError, "Signing CA"):
                app.inspect_certificate(cert, app.public_key(), key)
            with self.assertRaisesRegex(RuntimeError, "Public key"):
                app.inspect_certificate(cert, authority, app.public_key())

    def test_code_round_trip_and_replay(self):
        client = Mock()
        responses = [(200, {"data": {"code": "00112233"}}), (200, {"data": {"valid": False}}),
                     (200, {"data": {"valid": True}})]
        for replay in ((200, {"data": {"valid": True}}), (400, {"errors": ["malformed"]})):
            client.request.side_effect = responses + [replay]
            with self.assertRaises(RuntimeError):
                app.codes(client, "root", None)
        client.request.side_effect = responses + [(400, {"errors": ["code already used"]})]
        app.codes(client, "root", None)
        self.assertEqual(client.request.call_args.args[3]["code"], "00112233")

    def test_denial_requires_principal_error(self):
        client = Mock()
        client.request.side_effect = [(200, {"data": {"signed_key": "fixture"}}), (400, {"errors": ["bad key"]})]
        with patch.object(app, "public_key"), patch.object(app, "inspect_certificate"), \
                self.assertRaisesRegex(RuntimeError, "principal restrictions"):
            app.sign(client, "root", None, None)
