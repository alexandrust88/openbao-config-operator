"""Offline checks for AppRole isolation, response wrapping and revocation."""

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import approle as scenario


class AppRoleTests(unittest.TestCase):
    def test_scoped_references_and_use_limits(self):
        directory = scenario.lab.ROOT / "gitops/scenarios/approle"
        manifests = subprocess.check_output([scenario.lab.ROOT / "bin/yq", "ea", "-o=json", "[.]",
                                             directory / "root.yaml", directory / "kestrel.yaml"])
        objects = json.loads(manifests)
        self.assertEqual(len(objects), 9)
        for scope in scenario.SCOPES:
            name = "sparrow-" + scope
            specs = {o["kind"]: o["spec"] for o in objects if o["metadata"]["name"] == name}
            self.assertEqual(specs["AuthMount"]["path"], "sparrow")
            self.assertEqual(specs["AppRole"]["policyRefs"], [{"name": name}])
            self.assertEqual(specs["AppRole"]["secretIDNumUses"], 2)
            self.assertEqual(specs["AppRoleSecretID"]["numUses"], 1)
            self.assertEqual(specs["AppRoleSecretID"]["roleRef"], {"name": name})
            self.assertEqual(specs["AppRoleSecretID"]["writeSecretRef"]["name"], name + "-login")
            for spec in specs.values():
                self.assertEqual(spec.get("openbaoNamespace"), None if scope == "root" else "lab-" + scope)

    def test_wrap_header_is_scoped_to_issuance(self):
        bao = scenario.lab.Bao.__new__(scenario.lab.Bao)
        bao.base = "https://localhost/"
        bao.opener = MagicMock()
        bao.opener.open.return_value.__enter__.return_value.read.return_value = b"{}"
        bao.request("kestrel", "POST", "issue", wrap_ttl="60s")
        bao.request("root", "POST", "unwrap")
        issued, unwrapped = [c.args[0] for c in bao.opener.open.call_args_list]
        self.assertEqual(issued.get_header("X-vault-wrap-ttl"), "60s")
        self.assertEqual(issued.get_header("X-vault-namespace"), "lab-kestrel")
        self.assertFalse(unwrapped.has_header("X-vault-wrap-ttl"))

    def test_replay_must_be_denied_before_use(self):
        for status in (200, 404, 500):
            bao = Mock()
            bao.request.side_effect = [(200, {"wrap_info": {"token": "fixture"}}), (200, {}), (status, {})]
            with self.assertRaisesRegex(RuntimeError, "replay denial"):
                scenario.wrapped(bao, "root", None, None)

    def test_session_is_revoked_even_if_extra_permissions_are_present(self):
        bao = Mock()
        bao.request.side_effect = [(200, {"auth": {"client_token": "fixture", "policies": ["default"]}}), (204, {})]
        with self.assertRaisesRegex(RuntimeError, "unexpected AppRole policies"):
            scenario.session(bao, "root", {})
        self.assertEqual(bao.request.call_args.args[2], "auth/token/revoke-self")

    def test_failed_service_is_not_an_authorization_denial(self):
        bao = Mock()
        bao.request.return_value = (503, {})
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            scenario.reject_login(bao, "root", {}, "revoked")
