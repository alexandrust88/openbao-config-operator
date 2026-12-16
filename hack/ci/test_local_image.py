"""Check kind image selection without accessing a Docker daemon."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class LocalImage(unittest.TestCase):
    def test_require_complete_local_id(self):
        script = Path(__file__).with_name('local-image.sh')
        with tempfile.TemporaryDirectory() as tmp:
            docker = Path(tmp, 'docker')
            docker.write_text('''#!/bin/sh
case "$1" in
  image) echo "$ID" ;;
  tag) echo "$2 $3" > "$LOG" ;;
  *) exit 2 ;;
esac
''')
            docker.chmod(0o700)
            log = Path(tmp, 'tag')
            env = dict(PATH=tmp + os.pathsep + os.environ['PATH'], LOG=str(log))
            digest = 'a' * 64
            for value in ('sha256:' + digest[:12], digest, 'sha256:' + digest):
                result = subprocess.run([script, 'localhost:5000/demo:build'], env=dict(env, ID=value),
                                        capture_output=True, text=True)
                valid = value == 'sha256:' + digest
                self.assertEqual(result.returncode == 0, valid)
                self.assertEqual(log.exists(), valid)
            ref = 'localhost:5000/demo:' + digest
            self.assertEqual(result.stdout.strip(), ref)
            self.assertEqual(log.read_text().strip(), f'sha256:{digest} {ref}')
