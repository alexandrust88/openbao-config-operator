"""Execute the pasted login snippets with fake kubectl and bao commands."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

DOCS = Path(__file__).resolve().parents[2] / 'hack/docs'


def snippet(script, name):
    return script.split(f'[start:{name}]', 1)[1].split('# --8<-- [end:', 1)[0]


class Credentials(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.env = dict(PATH=f'{root}:/usr/bin:/bin', BAO_TOKEN='mock-default')
        for command, body in {
            'kubectl': '''
                case "$*" in *mock-jwt*|*mock-token*) exit 12 ;; esac
                case "$3" in
                    create) echo mock-jwt ;;
                    exec)
                        test "$4" = -i
                        while [ "$1" != -- ]; do shift; done
                        shift
                        exec "$@" ;;
                    get) printf '%032d' 0 | base64 ;;
                    *) exit 11 ;;
                esac
            ''',
            'bao': '''
                case "$*" in *mock-jwt*|*mock-token*) exit 12 ;; esac
                if [ "$1" = write ]; then
                    test "$(cat)" = mock-jwt
                    test "${!#}" = jwt=-
                    echo "${LOGIN_RESULT-mock-token}"
                    exit
                fi
                if [[ -z "$BAO_TOKEN" ]]; then echo unexpected-fallback; exit 0; fi
                test "$BAO_TOKEN" = mock-token
                if [[ $* == *payments* || $1 == policy ]]; then
                    if [[ $1 == policy ]]; then grep -Fq 'secret/data/*'; fi
                    echo "Code: 403. Errors:" >&2
                    exit 2
                fi
                printf '%032d' 0
            ''',
        }.items():
            binary = root / command
            binary.write_text('#!/bin/bash\nset -eu\n' + body)
            binary.chmod(0o700)

    def verify(self, script):
        result = subprocess.run(['bash', '-euo', 'pipefail', '-c', script], env=self.env,
                                capture_output=True, timeout=5, text=True)
        self.assertEqual(result.returncode, 0)
        for marker in ('mock-token', 'mock-jwt', '0' * 32):
            self.assertNotIn(marker, result.stdout + result.stderr)

    def test_application(self):
        script = (DOCS / 'quickstart.sh').read_text()
        self.verify(snippet(script, 'app-login') + snippet(script, 'secret'))

    def test_empty_login_stops_before_read(self):
        self.env['LOGIN_RESULT'] = ''
        script = (DOCS / 'quickstart.sh').read_text()
        result = subprocess.run(['bash', '-eu', '-c', snippet(script, 'app-login')],
                                env=self.env, capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b'Read ', result.stdout)

    def test_team(self):
        script = (DOCS / 'tutorial-team-onboarding.sh').read_text()
        self.verify(snippet(script, 'team-login') + '\nif denied=$(\n' +
                    snippet(script, 'team-denied') + '\n); then exit 1; else test "$?" = 2; fi')

    def test_tenant(self):
        script = (DOCS / 'tutorial-team-onboarding.sh').read_text()
        begin = script.index('tenant_jwt=')
        end = script.index('for ns in root tenant-b;', begin)
        self.verify('fail() { exit 1; }\n' + script[begin:end])
