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
        self.assertLess(profiles.index("freeipa"), min(i for i, p in enumerate(profiles) if p.startswith("db-")))
        for raw in ('[]', '["db-bad"]', '["../../tmp"]', '"ldap"'):
            with self.assertRaises(ValueError):
                suite.selected(raw)

    def test_ci_reuses_local_targets_without_installing_browser_twice(self):
        targets = set()
        for profile in suite.ORDER:
            command = suite.profile_command(profile)
            if profile == 'applications':
                self.assertEqual(command[-1], 'hack/lab/scenarios/run.py')
            elif profile.startswith('db-'):
                self.assertEqual(command, ['make', 'lab-database', 'DATABASE_PROFILE=' + profile[3:]])
            else:
                self.assertEqual(command, ['make', 'LAB_BROWSER_READY=true', 'lab-' + profile])
                targets.add(command[-1])
        plan = subprocess.check_output(['make', '-n', 'LAB_BROWSER_READY=true', *sorted(targets)], text=True)
        self.assertNotIn('npm ci', plan)
        local = subprocess.check_output(['make', '-n', 'lab-identity', 'lab-groups'], text=True)
        self.assertEqual(local.count('npm ci'), 1)

    def test_no_existing_cluster_is_modified(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="true", LAB_CONTEXT=suite.CONTEXT), \
                patch.object(subprocess, "check_output", return_value=suite.CONTEXT[5:] + "\n"), \
                patch.object(subprocess, "run") as call:
            with self.assertRaisesRegex(RuntimeError, "pre-existing"):
                suite.run(["audit"])
            call.assert_not_called()

    def test_reports_distinguish_repeated_suites_and_missing_results(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work, 'lab-reports')
            folder.mkdir()
            for name in ['db-mysql', 'db-postgresql']:
                (folder / (name + '.xml')).write_text(
                    '<testsuites><testsuite name="database"><testcase name="lease"/></testsuite></testsuites>')
            failed = ['identity']
            suite.combine_reports(Path(work), ['db-mysql', 'db-postgresql', 'identity', 'ldap'], failed)
            self.assertEqual(failed, ['identity', 'ldap'])
            report = suite.ET.parse(Path(work, 'lab-junit.xml')).getroot()
            self.assertEqual(report.get('tests'), '4')
            self.assertEqual(report.get('failures'), '2')
            self.assertEqual([item.get('name') for item in report][:2], ['db-mysql/database', 'db-postgresql/database'])

    def test_summary_rejects_missing_empty_and_failed_reports(self):
        for case in (None, '', '<testcase name="read"><failure/></testcase>',
                     '<testcase name="read"><error/></testcase>', '<testcase name="read"><skipped/></testcase>'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as work, \
                    patch.dict(os.environ, GITHUB_ACTIONS="true", LAB_CONTEXT=suite.CONTEXT,
                               RUNNER_TEMP=work, GITHUB_OUTPUT=work + "/output", GITHUB_STEP_SUMMARY=work + "/summary"), \
                    patch.object(subprocess, "check_output", return_value=""), patch.object(subprocess, "run"), \
                    redirect_stdout(io.StringIO()):
                if case is not None:
                    folder = Path(work, 'lab-reports')
                    folder.mkdir()
                    (folder / 'audit.xml').write_text(f'<testsuites><testsuite name="audit">{case}</testsuite></testsuites>')
                with self.assertRaisesRegex(SystemExit, "audit"):
                    suite.run(["audit"])
                self.assertIn("| audit | failed |", Path(work, "summary").read_text())

    def test_freeipa_preparation_overlaps_pki_and_failure_blocks_only_its_consumer(self):
        for status in (0, 1):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as work, \
                    patch.dict(os.environ, GITHUB_ACTIONS="true", LAB_CONTEXT=suite.CONTEXT,
                               RUNNER_TEMP=work, GITHUB_STEP_SUMMARY=work + "/summary"), \
                    patch.object(subprocess, "check_output", return_value=""), \
                    patch.object(subprocess, "Popen") as start, patch.object(subprocess, "run") as run, \
                    patch.object(suite, "combine_reports"), redirect_stdout(io.StringIO()):
                process = start.return_value.__enter__.return_value
                process.wait.return_value = status
                def execute(command, **kwargs):
                    if command[-1] == "lab-pki":
                        start.assert_called_once()
                        process.wait.assert_not_called()
                    if command[-1] == "lab-freeipa":
                        process.wait.assert_called_once()
                        self.assertEqual(kwargs["env"]["LAB_FREEIPA_READY"], "true")
                run.side_effect = execute
                if status:
                    with self.assertRaisesRegex(SystemExit, "freeipa"):
                        suite.run(["pki", "freeipa"])
                else:
                    suite.run(["pki", "freeipa"])
                commands = [call.args[0][-1] for call in run.call_args_list]
                self.assertEqual(commands.count("lab-freeipa"), int(status == 0))
                self.assertEqual(commands[-1], "hack/lab/freeipa/down.sh")

    @patch.object(suite, 'combine_reports', return_value=None)
    def test_build_once_and_keep_failure_after_later_success(self, combine):
        commands = []
        output = io.StringIO()

        def execute(command, **kwargs):
            commands.append(command)
            if command[-1] == "lab-ldap":
                self.assertEqual(os.environ.get("LAB_PLUGINS_INSTALLED"), "true")
                self.assertNotEqual(os.environ.get("LAB_LDAP_INSTALLED"), "true")
            if command[-1] == "lab-freeipa":
                self.assertEqual(os.environ.get("LAB_LDAP_INSTALLED"), "true")
            if command[-1] == "lab-identity":
                raise subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, GITHUB_ACTIONS="true",
                LAB_CONTEXT=suite.CONTEXT, RUNNER_TEMP=work, GITHUB_OUTPUT=work + "/output", GITHUB_STEP_SUMMARY=work + "/summary"), \
                patch.object(subprocess, "check_output", return_value=""), \
                patch.object(subprocess, "run", side_effect=execute), redirect_stdout(output):
            with self.assertRaisesRegex(SystemExit, "identity"):
                suite.run(["applications", "identity", "groups", "ldap", "freeipa"])
            self.assertEqual(commands.count(["hack/lab/up.sh", "raft"]), 1)
            self.assertEqual(commands.count(["hack/lab/plugins/build-image.sh"]), 1)
            self.assertEqual([cmd[-1] for cmd in commands if cmd[0] == "make"],
                             ["lab-identity", "lab-groups", "lab-ldap", "lab-freeipa"])
            self.assertEqual(sum("deployment/keycloak" in cmd for cmd in commands), 2)
            self.assertEqual(commands[-1], ["hack/lab/freeipa/down.sh"])
            self.assertNotIn("::group::", output.getvalue())
            self.assertIn("::error::identity failed during scenario (exit 1)", output.getvalue())
            result = Path(work, "summary").read_text()
            self.assertIn("| identity | failed |", result)
            self.assertIn("| freeipa | passed |", result)
