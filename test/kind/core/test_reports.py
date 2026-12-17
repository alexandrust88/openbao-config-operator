"""Exercise the artifact boundary without a cluster."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


class Reports(unittest.TestCase):
    def test_require_complete_results_without_publishing_client_output(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / 'chainsaw-test.yaml').write_text(
                'metadata: {name: demo}\nspec:\n  steps: [{name: login}]\n')
            raw = folder / 'raw.xml'
            public = folder / 'public.xml'
            env = dict(os.environ, PATH=f"{Path.cwd()}/bin:{os.environ['PATH']}")
            for result in ('', '<failure message="private"/>', '<skipped/>', '<error/>', 'missing', 'duplicate'):
                with self.subTest(result=result):
                    case = f'<testcase name="login">{result}<system-out>private</system-out></testcase>'
                    cases = '' if result == 'missing' else case * (2 if result == 'duplicate' else 1)
                    raw.write_text(f'<testsuites><testsuite name="demo">{cases}</testsuite></testsuites>')
                    run = subprocess.run(['python3', 'hack/e2e/check-report.py', raw, folder, public],
                                         capture_output=True, env=env)
                    self.assertEqual(run.returncode == 0, not result, run.stderr)
                    self.assertNotIn('private', public.read_text())
                    if 'failure' in result:
                        self.assertIsNotNone(ET.parse(public).find('.//failure'))
