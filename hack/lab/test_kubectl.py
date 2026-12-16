"""Check the cluster boundary before starting kubectl or a port forward."""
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

    def test_port_forward_rejects_early_exit(self):
        with patch.object(identity, "CONTEXT", "kind-alpha"), patch.object(identity.subprocess, "Popen") as start:
            start.return_value.stdout = iter(())
            start.return_value.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "did not start"), identity.forward("demo", "comet", 5672):
                self.fail("unexpected tunnel")
            self.assertEqual(start.call_args.args[0][:3], ["kubectl", "--context", "kind-alpha"])
            self.assertIn("--address=127.0.0.1", start.call_args.args[0])
            start.return_value.wait.assert_called_once_with(timeout=5)
