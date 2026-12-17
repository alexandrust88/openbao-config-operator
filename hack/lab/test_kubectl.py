"""Check the cluster boundary before starting kubectl or a port forward."""
import json
import unittest
from unittest.mock import patch

import identity


class KubectlTests(unittest.TestCase):
    def test_rejects_non_lab_context_before_starting_process(self):
        for context in ("production", "kind-", "kind-../shared"):
            with patch.object(identity, "CONTEXT", context), patch.object(identity.subprocess, "Popen") as start:
                with self.assertRaises(RuntimeError):
                    identity.kube("get", "pods")
                with self.assertRaises(RuntimeError), identity.forward("demo", "comet", 5672):
                    self.fail("unexpected tunnel")
                start.assert_not_called()

    def test_timeout_identifies_kind_and_current_reason_without_messages(self):
        items = [identity.cr(kind, "root-viewer", {}) for kind in ("IdentityGroupAlias", "JWTAuthRole")]
        status = json.dumps({"metadata": {"generation": 2}, "status": {"conditions": [
            {"type": "Ready", "status": "True", "observedGeneration": 1, "reason": "Old"},
            {"type": "Synced", "status": "False", "observedGeneration": 2,
             "reason": "ReferenceNotReady", "message": "sensitive output"},
        ]}})
        with patch.object(identity, "kube", return_value=status), patch.object(identity.time, "sleep"), \
                patch.object(identity.time, "monotonic", side_effect=[0, 0, 2]):
            with self.assertRaises(RuntimeError) as failed:
                identity.wait_ready(items, timeout=1)
        message = str(failed.exception)
        for kind in ("IdentityGroupAlias", "JWTAuthRole"):
            self.assertIn(kind + "/root-viewer", message)
        self.assertIn("ReferenceNotReady", message)
        self.assertNotIn("sensitive output", message)
        self.assertNotIn("Old", message)

    def test_port_forward_rejects_early_exit(self):
        with patch.object(identity, "CONTEXT", "kind-alpha"), patch.object(identity.subprocess, "Popen") as start:
            start.return_value.stdout = iter(())
            start.return_value.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "did not start"), identity.forward("demo", "comet", 5672):
                self.fail("unexpected tunnel")
            self.assertEqual(start.call_args.args[0][:3], ["kubectl", "--context", "kind-alpha"])
            self.assertIn("--address=127.0.0.1", start.call_args.args[0])
            start.return_value.wait.assert_called_once_with(timeout=5)
