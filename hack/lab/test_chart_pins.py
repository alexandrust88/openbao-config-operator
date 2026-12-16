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
        files = {
            'argo-cd': ('gitops/argocd.py', 'CHART_VERSION'),
            'authentik': ('authentik.py', 'CHART_VERSION'),
            'external-secrets': ('eso-up.sh', 'ESO_CHART_VERSION'),
            'cert-manager': ('pki-up.sh', 'CERT_MANAGER_CHART_VERSION'),
            'trust-manager': ('pki-up.sh', 'TRUST_MANAGER_CHART_VERSION'),
        }
        expected = []
        for chart, (path, key) in files.items():
            source = (LAB / path).read_text()
            self.assertIn('install-chart.sh', source)
            version = re.search(rf"^{key} *= *'?([v0-9.]+)'?$", source, re.M)
            self.assertIsNotNone(version, path)
            expected.append(f'{chart}-{version[1]}.tgz')
        actual = []
        for line in (LAB / 'charts.sha256').read_text().splitlines():
            self.assertRegex(line, r'^[0-9a-f]{64}  [\w.-]+\.tgz$')
            actual.append(line.split()[1])
        self.assertCountEqual(expected, actual)

    def test_argocd_guide_verifies_the_pinned_archive(self):
        guide = (LAB.parents[1] / 'docs/guides/argocd.md').read_text()
        pin = next(line for line in (LAB / 'charts.sha256').read_text().splitlines() if '  argo-cd-' in line)
        archive = pin.split()[1]
        version = archive.removeprefix('argo-cd-').removesuffix('.tgz')
        self.assertIn(f'helm pull argo/argo-cd --version {version}', guide)
        self.assertIn(pin, guide)
        self.assertIn(f'helm upgrade --install argocd ./{archive}', guide)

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
