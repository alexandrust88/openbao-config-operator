"""Exercise destructive setup and token forwarding without contacting Kubernetes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class Safety(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.env = dict(PATH=f'{self.root}:/usr/bin:/bin', KIND_CLUSTER='fixture', E2E_SKIP_IMAGE_BUILD='true',
                        HELM='helm', LOG=str(self.root / 'calls'))
        self.calls = Path(self.env['LOG'])
        self.calls.touch()

    def tool(self, name, body):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/bash\nset -eu\n' + body)
        path.chmod(0o700)

    def test_setup_preserves_existing_resources(self):
        self.tool('hack/e2e/tls.sh', 'echo tls >> "$LOG"; exit 1')
        shutil.copy(ROOT / 'hack/e2e/run.sh', self.root / 'hack/e2e')
        self.tool('kind', 'echo fixture')
        self.tool('helm', 'echo helm >> "$LOG"')
        self.tool('chainsaw', 'exit 1')
        self.tool('yq', 'echo 10')
        self.tool('kubectl', """
            case "$*" in
                'config current-context') echo kind-fixture ;;
                'get namespaces -o name')
                    if [[ $COLLISION == forbidden ]]; then exit 1; fi
                    echo namespace/default
                    if [[ $COLLISION == namespace/* ]]; then echo "$COLLISION"; fi ;;
                'get -f hack/e2e/openbao-auth.yaml '*)
                    if [[ $COLLISION == binding ]]; then echo existing; fi ;;
                'create namespace openbao')
                    echo create-bao >> "$LOG"
                    if [[ $COLLISION == concurrent-bao ]]; then exit 1; fi ;;
                'create -f hack/e2e/openbao-auth.yaml')
                    echo create-binding >> "$LOG"
                    if [[ $COLLISION == concurrent-binding ]]; then exit 1; fi ;;
                'delete namespace openbao '*) echo delete-bao >> "$LOG" ;;
                'delete -f hack/e2e/openbao-auth.yaml '*) echo delete-binding >> "$LOG" ;;
                *) echo mutation >> "$LOG"; exit 1 ;;
            esac
        """)
        for collision, expected in {
            'namespace/openbao': [], 'namespace/openbao-config-operator': [],
            'namespace/e2e-preexisting': [], 'binding': [], 'forbidden': [],
            'concurrent-bao': ['create-bao'],
            'concurrent-binding': ['create-bao', 'create-binding', 'delete-bao'],
            'tls': ['create-bao', 'create-binding', 'tls', 'delete-binding', 'delete-bao'],
        }.items():
            with self.subTest(collision=collision):
                self.calls.write_text('')
                result = subprocess.run([self.root / 'hack/e2e/run.sh'], env=self.env | {'COLLISION': collision},
                                        capture_output=True, timeout=5)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.calls.read_text().splitlines(), expected)

    def test_metrics_require_live_forward_and_valid_counters(self):
        self.tool('kubectl', """
            case "$3" in
                get) echo manager_replica ;;
                create) echo fixture ;;
                port-forward)
                    if [[ $MODE == occupied ]]; then exit 1; fi
                    echo 'Forwarding from 127.0.0.1:23456 -> 8443'
                    exec sleep 15 ;;
                *) exit 1 ;;
            esac
        """)
        self.tool('curl', """
            echo called >> "$LOG"
            [[ "$*" != *fixture* && "$*" == *127.0.0.1:23456/metrics* ]]
            grep -Fxq 'Authorization: Bearer fixture'
            if [[ $MODE == empty ]]; then echo '# no samples'; exit 0; fi
            echo 'obco_writes_total{kind="ACLPolicy"} 2'
            if [[ $MODE == partial ]]; then exit 1; fi
        """)
        script = (ROOT / 'test/livekit/kind.sh').read_text()
        function = script[script.index('operator_writes()'):script.index('observe() {')]
        for mode in ('occupied', 'empty', 'partial', 'valid'):
            with self.subTest(mode=mode):
                self.calls.write_text('')
                result = subprocess.run(['bash', '-ec', 'set -uo pipefail; operator_ns=demo; metrics_token=fixture; err() { :; };\n'
                                         + function + '\noperator_writes'], env=self.env | {'MODE': mode},
                                        capture_output=True, timeout=12)
                if mode == 'occupied':
                    self.assertEqual(self.calls.read_text(), '')
                self.assertEqual(result.returncode == 0, mode == 'valid')
                if mode == 'valid':
                    self.assertIn(b'ACLPolicy 2', result.stdout)
