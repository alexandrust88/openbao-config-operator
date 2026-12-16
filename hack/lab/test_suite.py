"""Check orchestration without connecting to a Kubernetes cluster."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import suite


class SuiteTests(unittest.TestCase):
    def test_schedule_matches_runner(self):
        selector = runpy.run_path(str(Path(__file__).parents[1] / "ci/lab-profiles.py"))
        profiles = suite.selected(json.dumps(selector["DEFAULT"]))
        self.assertCountEqual(profiles, selector["DEFAULT"])
        self.assertEqual(len(profiles), len(set(profiles)))
        self.assertLess(profiles.index("ldap"), profiles.index("freeipa"))
        for raw in ('[]', '["db-bad"]', '["../../tmp"]', '"ldap"'):
            with self.assertRaises(ValueError):
                suite.selected(raw)

    def test_no_existing_cluster_is_modified(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="true", LAB_CONTEXT=suite.CONTEXT), \
                patch.object(subprocess, "check_output", return_value=suite.CONTEXT[5:] + "\n"), \
                patch.object(subprocess, "run") as call:
            with self.assertRaisesRegex(RuntimeError, "pre-existing"):
                suite.run(["audit"])
            call.assert_not_called()

    def test_build_once_and_keep_failure_after_later_success(self):
        commands = []
        output = io.StringIO()

        def execute(command, **kwargs):
            commands.append(command)
            if command[-1] == "ldap":
                self.assertEqual(os.environ.get("LAB_PLUGINS_INSTALLED"), "true")
                self.assertNotEqual(os.environ.get("LAB_LDAP_INSTALLED"), "true")
            if command[-1] == "freeipa":
                self.assertEqual(os.environ.get("LAB_LDAP_INSTALLED"), "true")
            if command[-1] == "identity":
                raise subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, GITHUB_ACTIONS="true",
                LAB_CONTEXT=suite.CONTEXT, GITHUB_OUTPUT=work + "/output", GITHUB_STEP_SUMMARY=work + "/summary"), \
                patch.object(subprocess, "check_output", return_value=""), \
                patch.object(subprocess, "run", side_effect=execute), redirect_stdout(output):
            with self.assertRaisesRegex(SystemExit, "identity"):
                suite.run(["applications", "identity", "groups", "ldap", "freeipa"])
            self.assertEqual(commands.count(["hack/lab/up.sh", "raft"]), 1)
            self.assertEqual(commands.count(["hack/lab/plugins/build-image.sh"]), 1)
            self.assertEqual([cmd[-1] for cmd in commands if cmd[0] == "bash"],
                             ["applications", "identity", "groups", "ldap", "freeipa"])
            self.assertEqual(sum("deployment/keycloak" in cmd for cmd in commands), 2)
            self.assertNotIn("::group::", output.getvalue())
            self.assertIn("::error::identity failed during scenario (exit 1)", output.getvalue())
            result = Path(work, "summary").read_text()
            self.assertIn("| identity | failed |", result)
            self.assertIn("| freeipa | passed |", result)
