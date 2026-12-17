"""Check the authenticator, enforcement bindings and denial semantics without a cluster."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mfa


class MFATests(unittest.TestCase):
    def test_rfc6238_sha256_vector(self):
        seed = base64.b32encode(b"12345678901234567890123456789012").decode().rstrip("=")
        url = f"otpauth://totp/test?period=30&digits=8&algorithm=SHA256&secret={seed}"
        self.assertEqual(mfa.authenticator(url, 59), "46119246")
        with self.assertRaises(RuntimeError):
            mfa.authenticator(url.replace("SHA256", "SHA1"), 59)

    def test_dynamic_links(self):
        root = mfa.lab.ROOT
        build = os.getenv("KUSTOMIZE", str(root / "bin/kustomize"))
        yaml = subprocess.check_output([build, "build", root / "gitops/scenarios/mfa"], text=True)
        items = json.loads(subprocess.check_output([os.getenv("YQ", str(root / "bin/yq")), "ea", "-o=json", "[.]"],
                                                    input=yaml, text=True))
        self.assertNotIn("Secret", [o["kind"] for o in items])
        for scope in mfa.SCOPES:
            name = "oriole-" + scope
            specs = {o["kind"]: o["spec"] for o in items if o["metadata"]["name"] == name}
            self.assertEqual(specs["MFALoginEnforcement"]["authMounts"], [{"mountRef": {"name": name}}])
            self.assertEqual(specs["MFALoginEnforcement"]["mfaMethods"], [{"methodRef": {"name": name}}])
            self.assertEqual(specs["IdentityEntityAlias"]["creationPolicy"], "CreateOrAdopt")
            self.assertEqual(specs["IdentityEntityAlias"]["mountRef"], {"name": name})
            self.assertEqual(specs["IdentityEntityAlias"]["entityRef"], {"name": name})
            self.assertEqual(specs["IdentityEntityAlias"]["aliasName"], specs["UserpassUser"]["name"])
            self.assertEqual(specs["MFAMethod"]["totp"]["algorithm"], "SHA256")

    def test_wrong_entity_revokes_the_session(self):
        bao = Mock()
        bao.request.return_value = (204, {})
        auth = dict(client_token="session", entity_id="other", policies=["oriole-session"])
        with patch.object(mfa.lab, "read_secret"), patch.object(mfa, "challenge"), \
                patch.object(mfa, "authenticator", return_value="12345678"), \
                patch.object(mfa, "validate", side_effect=[None, auth]), \
                self.assertRaisesRegex(RuntimeError, "unexpected identity"):
            mfa.verify_login(bao, "root", "method", "expected", "url")
        bao.request.assert_called_once_with("root", "POST", "auth/token/revoke-self", {}, "session")

    def test_password_alone_and_wrong_method_fail(self):
        bao = Mock()
        method = {"type": "totp", "id": "test", "uses_passcode": True}
        auth = {"mfa_requirement": {"mfa_request_id": "id", "mfa_constraints": {"oriole-root": {"any": [method]}}}}
        bao.request.return_value = (200, {"auth": auth})
        self.assertEqual(mfa.challenge(bao, "root", {}, "test"), "id")
        with self.assertRaises(RuntimeError):
            mfa.challenge(bao, "root", {}, "other")
        auth["client_token"] = "unexpected"
        with self.assertRaises(RuntimeError):
            mfa.challenge(bao, "root", {}, "test")

    def test_replay_needs_an_mfa_specific_denial(self):
        bao = Mock()
        for result in ((200, {}), (500, {}), (403, {"errors": ["permission denied"]})):
            bao.request.return_value = result
            with self.assertRaises(RuntimeError):
                mfa.validate(bao, "root", "request", "method", "fixture", False)
        bao.request.return_value = 403, {"errors": ["MFA credentials not supplied or incorrect"]}
        mfa.validate(bao, "root", "request", "method", "fixture", False)
