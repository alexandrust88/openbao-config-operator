"""Offline checks for the Dependency-Track v5 import probe."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("dtrack", Path(__file__).with_name("dependency-track-lab.py"))
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class DependencyTrackTest(unittest.TestCase):
    def test_bootstrap_waits_for_init_and_public_api(self):
        with patch.object(lab, "HTTPConnection") as connect, patch.object(lab.time, "sleep"):
            connection = connect.return_value
            ready = unittest.mock.Mock(status=200)
            connection.getresponse.side_effect = [
                unittest.mock.Mock(status=503), ready, ConnectionRefusedError(), ready, ready,
                RuntimeError("authentication reached"),
            ]
            with self.assertRaisesRegex(RuntimeError, "authentication reached"):
                lab.bootstrap()
            self.assertEqual([call.args[1] for call in connect.call_args_list], [9000, 9000, 8080, 9000, 8080, 8080])
            self.assertEqual([call.args[:2] for call in connection.request.call_args_list[:5]],
                             [("GET", "/health"), ("GET", "/health"), ("GET", "/api/version"),
                              ("GET", "/health"), ("GET", "/api/version")])
            self.assertEqual(connection.close.call_count, 6)

    def test_startup_timeout_reports_only_safe_probe_details(self):
        for result, expected in ((unittest.mock.Mock(status=503), "9000/health HTTP 503"),
                                 (ConnectionRefusedError("private response"), "9000/health ConnectionRefusedError")):
            with patch.object(lab, "HTTPConnection") as connect, patch.object(lab.time, "sleep"), \
                    patch.object(lab.time, "monotonic", side_effect=[0, 200]):
                connect.return_value.getresponse.side_effect = [result]
                with self.assertRaisesRegex(RuntimeError, expected) as raised:
                    lab.bootstrap()
                self.assertNotIn("private response", str(raised.exception))

    def test_requires_completed_event(self):
        for state in (None, "PENDING", "RUNNING"):
            self.assertFalse(lab.completed({"processing": state is not None, "status": state}))
        with self.assertRaisesRegex(RuntimeError, "processing failed"):
            lab.completed({"processing": False, "status": "FAILED"})
        self.assertTrue(lab.completed({"processing": False, "status": "COMPLETED"}))
