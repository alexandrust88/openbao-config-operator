"""Offline checks for the CLI boundary used by Chainsaw readbacks."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[3] / 'hack/e2e/bin'


class Runner(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        token = root / 'token'
        token.write_text('fixture-only')
        self.env = dict(PATH=f'{root}:{BIN}:/usr/bin:/bin', E2E_TOKEN_FILE=str(token),
                        E2E_BAO_NAMESPACE='openbao', E2E_BAO_ADDR='https://service.invalid')
        for name, script in {
            'kubectl': """
                case "$*" in *fixture-only*) exit 12;; esac
                while [ "$1" != -- ]; do shift; done
                shift
                exec "$@"
            """,
            'bao': """
                test "$BAO_TOKEN" = fixture-only
                test "$BAO_SKIP_VERIFY" = false
                case "$1" in
                    write) echo "$BAO_NAMESPACE"; cat ;;
                    read)
                        if [ -f "${CALLS:-}" ] && grep -Fqx "$BAO_NAMESPACE namespace delete ${2##*/}" "$CALLS"; then
                            echo "No value found at $2" >&2
                            exit 2
                        fi
                        echo "$RESPONSE" >&2
                        exit "${READ_EXIT:-2}" ;;
                    namespace) echo "$BAO_NAMESPACE $*" >>"$CALLS" ;;
                esac
            """,
        }.items():
            binary = root / name
            binary.write_text('#!/bin/sh\nset -eu\n' + script)
            binary.chmod(0o700)

    def test_namespace_and_stdin(self):
        for namespace in ('-', 'child'):
            result = subprocess.run(['e2e-bao', namespace, 'write', 'demo', '-'], env=self.env,
                                    capture_output=True, text=True, input='{}', check=True)
            self.assertEqual(result.stdout, ('child' if namespace == 'child' else '') + '\n{}')
            self.assertEqual(result.stderr, '')

    def test_only_missing_is_absent(self):
        for response, missing in [('No value found at demo', True), ('permission denied', False),
                                  ('No value found at demo-other', False), ('connection refused', False)]:
            result = subprocess.run(['e2e-bao-absent', '-', 'demo'], env=self.env | {'RESPONSE': response},
                                    capture_output=True, stdin=subprocess.DEVNULL)
            self.assertEqual(result.returncode == 0, missing, response)

    def test_namespace_cleanup_rejects_failed_reads(self):
        calls = Path(self.env['E2E_TOKEN_FILE']).parent / 'calls'
        message = 'No value found at sys/namespaces/e2e-lifecycle-demo'
        for response, code, expected in [(message, 2, 0), (message, 1, 2), ('permission denied', 2, 2)]:
            with self.subTest(response=response, code=code):
                result = subprocess.run(['e2e-bao-delete-namespace', 'e2e-lifecycle-demo', 'child'],
                                        env=self.env | {'RESPONSE': response, 'READ_EXIT': str(code), 'CALLS': str(calls)},
                                        capture_output=True, stdin=subprocess.DEVNULL)
                self.assertEqual(result.returncode, expected)
                self.assertFalse(calls.exists())

    def test_namespace_cleanup_waits_for_child_before_parent(self):
        calls = Path(self.env['E2E_TOKEN_FILE']).parent / 'calls'
        subprocess.run(['e2e-bao-delete-namespace', 'e2e-lifecycle-demo', 'child'],
                       env=self.env | {'RESPONSE': 'present', 'READ_EXIT': '0', 'CALLS': str(calls)},
                       capture_output=True, stdin=subprocess.DEVNULL, check=True, timeout=10)
        self.assertEqual(calls.read_text().splitlines(),
                         ['e2e-lifecycle-demo namespace delete child', ' namespace delete e2e-lifecycle-demo'])
