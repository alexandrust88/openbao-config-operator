"""Offline checks for the combined lab's transit manifests and assertions."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tenant_transit as transit


class TenantTransitTest(unittest.TestCase):
    def test_operator_resources(self):
        with patch.object(transit.identity, "apply") as apply, patch.object(transit.identity, "wait_ready") as wait:
            transit.setup()
        self.assertEqual(wait.call_args_list, apply.call_args_list)
        mounts, configs, keys = [call.args[0] for call in apply.call_args_list]
        for tenant, mount, config, key in zip(transit.identity.TENANTS, mounts, configs, keys):
            for item in (mount, config, key):
                self.assertEqual(item["metadata"]["name"], "team-transit-" + tenant)
                self.assertEqual(item["spec"].get("openbaoNamespace"), None if tenant == "root" else "lab-" + tenant)
            self.assertEqual(mount["spec"]["path"], "team-transit")
            self.assertTrue(config["spec"]["disableUpsert"])
            self.assertEqual(key["spec"]["name"], "workload")
            self.assertFalse(key["spec"]["exportable"])
            self.assertEqual(key["spec"]["minDecryptionVersion"], 1)

    def test_patch_waits_for_the_tenant_key(self):
        obj = {"metadata": {"name": "team-transit-beta"}}
        with patch.object(transit.identity, "kube", return_value=json.dumps(obj)) as kube, \
                patch.object(transit.identity, "wait_ready") as wait:
            transit.set_floor("beta", 3)
        args = kube.call_args.args
        self.assertIn("team-transit-beta", args)
        self.assertEqual(json.loads(args[args.index("-p") + 1]), {"spec": {"minDecryptionVersion": 3}})
        wait.assert_called_once_with([obj])

    @patch.object(transit, "set_floor")
    def test_rotation_and_rewrap(self, patch_floor):
        plaintext = base64.b64encode(b"certificate").decode()
        version_error = "ciphertext or signature version is disallowed by policy (too old)"
        responses = [
            (200, {"data": {"type": "aes256-gcm96", "latest_version": 2, "exportable": False,
                            "allow_plaintext_backup": False, "deletion_allowed": False}}),
            (403, {}), (403, {}),
            (200, {"data": {"key_version": 1, "ciphertext": "first"}}),
            (200, {"data": {"latest_version": 3}}),
            (200, {"data": {"key_version": 3, "ciphertext": "third"}}),
            (200, {"data": {"plaintext": plaintext}}),
            (200, {"data": {"plaintext": plaintext}}),
            (200, {"data": {"min_decryption_version": 3}}),
            (207, {"data": {"batch_results": [
                {"reference": "falcon-alpha", "plaintext": "", "error": version_error},
                {"reference": "falcon-gamma", "plaintext": plaintext}]}}),
            (200, {"data": {"plaintext": plaintext}}),
        ]
        bao = Mock()
        bao.request.side_effect = responses
        self.assertEqual(transit.exercise(bao, "alpha", "fixture", "certificate"), "first")
        calls = bao.request.call_args_list
        self.assertTrue(all(call.args[0] == "alpha" and call.args[-1] == "fixture" for call in calls))
        self.assertEqual(calls[3].args[3], {"plaintext": plaintext, "key_version": 1})
        self.assertEqual([call.args[3]["ciphertext"] for call in calls[6:8]], ["first", "third"])
        self.assertEqual([c.args for c in patch_floor.call_args_list], [("alpha", 3), ("alpha", 1)])
        self.assertEqual([item["ciphertext"] for item in calls[9].args[3]["batch_input"]], ["first", "third"])
        for index in (1, 2, 4, 5, 7, 8, 9, 10):
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                altered = responses.copy()
                altered[index] = (200, {"data": {"latest_version": 2, "key_version": 2, "min_decryption_version": 1,
                                                   "plaintext": "wrong"}})
                bao.request.side_effect = altered
                transit.exercise(bao, "alpha", "fixture", "certificate")

        for index, override in ((0, {"error": "cipher: message authentication failed"}),
                                (0, {"plaintext": plaintext}), (0, {"reference": "wrong"}),
                                (1, {"plaintext": "wrong"}), (1, {"error": "unexpected"})):
            with self.subTest(index=index, override=override):
                patch_floor.reset_mock()
                altered = responses.copy()
                batch = responses[9][1]["data"]["batch_results"].copy()
                batch[index] = {**batch[index], **override}
                altered[9] = (207, {"data": {"batch_results": batch}})
                bao.request.side_effect = altered
                with self.assertRaises(RuntimeError):
                    transit.exercise(bao, "alpha", "fixture", "certificate")
                self.assertEqual([c.args for c in patch_floor.call_args_list], [("alpha", 3), ("alpha", 1)])

    def test_foreign_ciphertext_must_fail_authentication(self):
        bao = Mock()
        bao.request.return_value = (400, {"errors": ["cipher: message authentication failed"]})
        transit.verify_isolation(bao, "beta", "fixture", "foreign")
        for result in ((403, {}), (200, {}), (400, {"errors": ["invalid ciphertext: version is too new"]})):
            bao.request.return_value = result
            with self.assertRaises(RuntimeError):
                transit.verify_isolation(bao, "beta", "fixture", "foreign")
