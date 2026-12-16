"""Offline RADIUS packet, GitOps and effective ACL checks."""
import json
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import radius
import radius_server as server


class RadiusTests(unittest.TestCase):
    def test_scoped_bindings(self):
        root = radius.lab.ROOT
        resources = []
        for layer, kinds in (("radius-mounts", {"BaoNamespace", "AuthMount", "ACLPolicy"}),
                             ("radius", {"RADIUSAuthConfig", "RADIUSAuthUser"})):
            rendered = subprocess.check_output([root / "bin/kustomize", "build", root / "gitops/scenarios" / layer])
            items = json.loads(subprocess.check_output([root / "bin/yq", "ea", "-o=json", "[.]", "-"], input=rendered))
            self.assertEqual({obj["kind"] for obj in items}, kinds)
            resources.extend(items)
        self.assertEqual(len(resources), 11)
        for scope in radius.SCOPES:
            namespace = None if scope == "root" else "lab-" + scope
            specs = {o["kind"]: o["spec"] for o in resources if o["metadata"]["name"] == "radar-" + scope}
            self.assertTrue(all(spec.get("openbaoNamespace") == namespace for spec in specs.values()))
            self.assertEqual(specs["AuthMount"]["pluginRef"]["name"], "lab-auth-radius")
            config = specs["RADIUSAuthConfig"]
            self.assertEqual(config["host"], "radar." + radius.NAMESPACE + ".svc")
            self.assertEqual(config["secretSecretRef"], {"name": "radar-key", "key": "shared"})
            self.assertEqual(config["unregisteredUserPolicies"], ["radar-guest"])
            self.assertEqual(specs["RADIUSAuthUser"]["name"], "pilot-" + scope)
            self.assertEqual(specs["RADIUSAuthUser"]["policies"], ["radar-captain"])

    def test_directory_packet(self):
        key, nonce, value = (secrets.token_bytes(16) for _ in range(3))
        users = {b"pilot-root": value}
        masked = bytes(a ^ b for a, b in zip(value, server.digest(key + nonce), strict=True))
        attrs = b"\x01\x0cpilot-root\x02\x12" + masked + b"\x20\x0cradar-root\x05\x06\0\0\0\x0a"
        packet = struct.pack("!BBH", 1, 42, 20 + len(attrs)) + nonce + attrs
        header = struct.pack("!BBH", 2, 42, 20)
        self.assertEqual(server.response(packet, key, users), header + server.digest(header + nonce + key))
        self.assertEqual(server.response(packet, key, {})[0], 3)
        self.assertEqual(server.response(packet, key, {b"pilot-root": secrets.token_bytes(16)})[0], 3)
        self.assertIsNone(server.response(packet[:-1], key, users))
        self.assertIsNone(server.response(packet[:21] + b"\x00" + packet[22:], key, users))

    def test_rejects_transport_error_as_login_denial_and_revokes_sessions(self):
        bao = Mock()
        users = {"pilot-" + name: secrets.token_hex(8) for name in radius.SCOPES}
        def login(role):
            return 200, {"auth": {"policies": ["radar-" + role], "client_token": secrets.token_hex(16)}}

        for message in ("access denied by the authentication server", "timeout"):
            bao.request.side_effect = [login("captain"), (200, {}), (204, {}), login("guest"), (403, {}),
                                       (204, {}), (400, {"errors": [message]})]
            if message == "timeout":
                with self.assertRaisesRegex(RuntimeError, "Access-Reject"):
                    radius.exercise(bao, "root", users)
            else:
                radius.exercise(bao, "root", users)
        self.assertEqual(sum(call.args[2] == "auth/token/revoke-self" for call in bao.request.call_args_list), 4)

    def test_prepare_separates_credentials(self):
        with patch.object(Path, "read_text", return_value="fixture"), patch.object(radius.lab, "apply") as apply, \
                patch.object(radius.lab, "kube"), patch.object(radius.lab, "wait_ready"):
            radius.prepare()
        key, directory = apply.call_args_list[1].args[0]
        self.assertEqual(set(key["stringData"]), {"shared"})
        self.assertEqual(key["stringData"]["shared"], directory["stringData"]["shared"])
        self.assertNotEqual(directory["stringData"]["pilot-root"], directory["stringData"]["pilot-vega"])
        self.assertEqual(key["metadata"]["namespace"], "obco-lab")
        self.assertEqual(directory["metadata"]["namespace"], radius.NAMESPACE)
