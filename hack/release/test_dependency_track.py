"""Offline checks for the Dependency-Track v5 import probe."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("dtrack", Path(__file__).with_name("dependency-track-lab.py"))
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class DependencyTrackTest(unittest.TestCase):
    def test_waits_for_management_port_before_authentication(self):
        with patch.object(lab, "HTTPConnection") as connect, patch.object(lab.time, "sleep"):
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            unauthorized = unittest.mock.Mock(status=401)
            connection.getresponse.side_effect = [response, response, unauthorized]
            connection.request.side_effect = [None, ConnectionRefusedError(), None, None, RuntimeError("authentication reached")]
            with self.assertRaisesRegex(RuntimeError, "authentication reached"):
                lab.bootstrap()
            self.assertEqual([call.args[1] for call in connect.call_args_list], [9000, 8080, 9000, 8080, 8080])
            self.assertEqual(connection.request.call_args_list[0].args[:2], ("GET", "/health/ready"))
            self.assertEqual(connection.request.call_args_list[3].args[:2], ("GET", "/api/v1/team"))
            self.assertEqual(connection.close.call_count, 5)

    def test_requires_completed_event(self):
        for state in (None, "PENDING", "RUNNING"):
            self.assertFalse(lab.completed({"processing": state is not None, "status": state}))
        with self.assertRaisesRegex(RuntimeError, "processing failed"):
            lab.completed({"processing": False, "status": "FAILED"})
        self.assertTrue(lab.completed({"processing": False, "status": "COMPLETED"}))
