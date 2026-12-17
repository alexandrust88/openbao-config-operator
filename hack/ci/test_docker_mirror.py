"""Exercise the hosted runner setup without touching the host Docker daemon."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class DockerMirrorTests(unittest.TestCase):
    def test_runner_configuration(self):
        script = Path(__file__).with_name('docker-mirror.sh')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'config'
            config.write_text('{"debug":false,"registry-mirrors":["https://existing.example"]}')
            for name, body in {
                'sudo': '''case "$1" in
  test) exit 0 ;;
  cat) cat "$RUNNER_TEMP/config" ;;
  dockerd) exit "$VALIDATION" ;;
  install) cp "$4" "$RUNNER_TEMP/config" ;;
  systemctl) touch "$RUNNER_TEMP/reloaded" ;;
  *) exit 2 ;;
esac''',
                'docker': '''jq '."registry-mirrors"' "$RUNNER_TEMP/config"''',
            }.items():
                command = root / name
                command.write_text('#!/bin/sh\n' + body)
                command.chmod(0o700)
            for runner, validation in [('self-hosted', '0'), ('github-hosted', '1'), ('github-hosted', '0')]:
                env = dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'], GITHUB_ACTIONS='true',
                           RUNNER_ENVIRONMENT=runner, RUNNER_TEMP=tmp, VALIDATION=validation)
                result = subprocess.run(['bash', script], env=env, capture_output=True, text=True)
                valid = runner == 'github-hosted' and validation == '0'
                self.assertEqual(result.returncode == 0, valid, result.stderr)
                self.assertEqual((root / 'reloaded').exists(), valid)
                mirrors = ['https://existing.example']
                if valid:
                    mirrors.insert(0, 'https://mirror.gcr.io')
                self.assertEqual(json.loads(config.read_text()), {'debug': False, 'registry-mirrors': mirrors})

    def test_kind_mirror_only_on_fresh_hosted_nodes(self):
        script = Path(__file__).with_name('kind-mirror.sh')
        with tempfile.TemporaryDirectory() as tmp:
            docker = Path(tmp, 'docker')
            docker.write_text('#!/bin/sh\necho "$@"\ncat\n')
            docker.chmod(0o700)
            env = dict(PATH=tmp + os.pathsep + os.environ['PATH'])
            command = ['bash', script, 'test-lab']
            self.assertEqual(subprocess.check_output(command, env=env), b'')
            env.update(GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted')
            output = subprocess.check_output(command, env=env, text=True)
            self.assertIn('exec -i test-lab-control-plane', output)
            self.assertIn('https://mirror.gcr.io', output)
            self.assertIn('capabilities = ["pull"]', output)
            self.assertNotIn('skip_verify', output)
