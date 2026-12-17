"""Verify lab chart pins offline, including refusal before Helm can install."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

LAB = Path(__file__).parent


class ChartPins(unittest.TestCase):
    def test_versions_have_exactly_one_pin(self):
        expected = []
        for path in ('gitops/argocd.py', 'authentik.py', 'eso-up.sh', 'pki-up.sh'):
            source = (LAB / path).read_text()
            self.assertIn('install-chart.sh', source)
            charts = re.findall(
                r"^# renovate: datasource=helm depName=(\S+) .*\n"
                r"[A-Z_]*CHART_VERSION *= *'?([v0-9.]+)'?$", source, re.M)
            self.assertTrue(charts, path)
            expected.extend(f'{name}-{version}.tgz' for name, version in charts)
        actual = []
        for line in (LAB / 'charts.sha256').read_text().splitlines():
            self.assertRegex(line, r'^[0-9a-f]{64}  [\w.-]+\.tgz$')
            actual.append(line.split()[1])
        self.assertCountEqual(expected, actual)

    def test_argocd_guide_verifies_the_pinned_archive(self):
        guide = (LAB.parents[1] / 'docs/guides/argocd.md').read_text()
        pin = next(line for line in (LAB / 'charts.sha256').read_text().splitlines() if '  argo-cd-' in line)
        digest, archive = pin.split()
        snippet = guide.split('helm repo update argo\n', 1)[1].split('kubectl wait', 1)[0]
        self.assertIn(pin, snippet)
        fixture = hashlib.sha256(b'verified').hexdigest()
        mock = """
helm() {
    case "$1" in
        pull) printf '%s' "$payload" > "argo-cd-$4.tgz" ;;
        upgrade) echo "$4" > installed ;;
        *) return 1 ;;
    esac
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            installed = Path(tmp) / 'installed'
            for payload in ('tampered', 'verified'):
                result = subprocess.run(
                    ['bash', '-eu', '-c', mock + snippet.replace(digest, fixture)],
                    cwd=tmp, env={'PATH': '/usr/bin:/bin', 'payload': payload},
                    capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, payload == 'verified', result.stderr)
                self.assertEqual(installed.exists(), payload == 'verified')
            self.assertEqual(installed.read_text().strip(), f'./{archive}')

    def test_only_verified_archive_reaches_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = shutil.copy(LAB / 'install-chart.sh', root)
            digest = hashlib.sha256(b'verified').hexdigest()
            (root / 'charts.sha256').write_text(f'{digest}  demo-1.0.tgz\n')
            helm = root / 'helm'
            helm.write_text('''#!/usr/bin/env bash
set -eu
case $1 in
  pull) cp payload "${!#}/demo-1.0.tgz" ;;
  upgrade) cp "$4" installed ;;
  *) exit 2 ;;
esac
''')
            helm.chmod(0o700)
            for payload in ('tampered', 'verified'):
                (root / 'payload').write_text(payload)
                result = subprocess.run([script, helm, '', 'repo/demo', '1.0', 'demo'],
                                        cwd=root, capture_output=True)
                self.assertEqual(result.returncode == 0, payload == 'verified')
                self.assertEqual((root / 'installed').exists(), payload == 'verified')
            self.assertEqual((root / 'installed').read_text(), 'verified')
