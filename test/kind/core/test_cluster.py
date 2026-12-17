"""The disposable target may clean up only a cluster it created."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class Cluster(unittest.TestCase):
    def test_creation_collision_and_failed_suite(self):
        makefile = Path('Makefile').read_text()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / 'Makefile').write_text(
                'SHELL=/bin/bash\n.SHELLFLAGS=-ec\nKIND=./kind\nKIND_CLUSTER=demo\n'
                'kind helm yq chainsaw:\n\t@true\n' +
                makefile[makefile.index('KIND_CLUSTER ?='):makefile.index('.PHONY: lint\n')])
            for name, script in {
                'kind': '''echo "$1" >> calls
case "$1" in
  get) test ! -f created || echo demo ;;
  create) test "$COLLISION" = no && touch created ;;
esac''',
                'hack/ci/kind-mirror.sh': 'echo mirror >> calls',
                'hack/e2e/run.sh': 'echo run >> calls; exit 1',
            }.items():
                path = folder / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text('#!/bin/bash\n' + script + '\n')
                path.chmod(0o700)
            for collision in ('yes', 'no'):
                with self.subTest(collision=collision):
                    calls = folder / 'calls'
                    calls.write_text('')
                    run = subprocess.run(['make', 'test-e2e'], cwd=folder, env=dict(os.environ, COLLISION=collision),
                                         capture_output=True, timeout=10)
                    self.assertNotEqual(run.returncode, 0)
                    self.assertEqual([x for x in calls.read_text().splitlines() if x != 'get'],
                                     ['create'] if collision == 'yes' else ['create', 'mirror', 'run', 'delete'])

    def test_ci_setup_waits_for_both_jobs_before_loading(self):
        script = Path('hack/ci/prepare-kind.sh').resolve()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for name, body in {
                'make': 'test "$1" != "$FAIL"',
                'hack/ci/kind-mirror.sh': 'test "$FAIL" != mirror',
                'hack/ci/local-image.sh': 'echo "$1-resolved"',
                'bin/kind': 'echo "$*" > loaded',
            }.items():
                path = folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('#!/bin/bash\n' + body + '\n')
                path.chmod(0o700)
            for fail in ['create-test-e2e', 'mirror', 'docker-build-host', 'helm', '']:
                with self.subTest(fail=fail):
                    output, environment = folder / 'output', folder / 'env'
                    output.write_text('')
                    environment.write_text('')
                    env = dict(PATH=f'{work}:/usr/bin:/bin', KIND_CLUSTER='demo', E2E_IMG='fixture',
                               ARTIFACTS_DIR=work, GITHUB_OUTPUT=str(output), GITHUB_ENV=str(environment), FAIL=fail)
                    run = subprocess.run([script, 'E2E_IMG'], cwd=work, env=env, capture_output=True, timeout=10)
                    self.assertEqual(run.returncode == 0, not fail, run.stderr)
                    self.assertEqual(output.read_text().strip(), '' if fail == 'create-test-e2e' else 'created=true')
                    self.assertEqual(environment.read_text().strip(), '' if fail else 'E2E_IMG=fixture-resolved')
                    self.assertEqual((folder / 'loaded').exists(), not fail)
