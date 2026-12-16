"""Offline checks for the same manifests and assertions used by the kind profile."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('LAB_CONTEXT', 'kind-unit-test')
os.environ.setdefault('LAB_NAMESPACE', 'obco-lab')
os.environ.setdefault('LAB_CONNECTION', 'lab-openbao')
import scenarios


class ExampleTests(unittest.TestCase):
    def setUp(self):
        self.bao = Mock()
        self.scenario = scenarios.Scenario(self.bao, 'fixture', 'root')
        self.addCleanup(scenarios.lab.select_tenant, 'root')

    def test_examples_are_self_contained_and_cover_all_kinds(self):
        for tier in ('simple', 'advanced', 'key-transfer'):
            with self.subTest(tier=tier):
                resources = scenarios.examples(tier)
                seen = set()
                for obj in resources:
                    spec = obj['spec']
                    self.assertEqual(obj['metadata']['namespace'], 'obco-lab')
                    self.assertEqual(spec['connectionRef']['name'], 'lab-openbao')
                    if obj['kind'] != 'SecretsMount':
                        self.assertIn(('SecretsMount', spec['mountPath']), seen)
                    for ref in ('signer', 'issuer'):
                        if 'issuerRef' in spec.get(ref, {}):
                            self.assertIn(('PKIIssuer', spec[ref]['issuerRef']['name']), seen)
                    item = obj['kind'], obj['metadata']['name']
                    self.assertNotIn(item, seen)
                    seen.add(item)
                expected = {'SecretsMount', 'PKIIssuer', 'PKIRole'}
                if tier == 'advanced':
                    expected |= {'PKIKey', 'PKIKeyConfig', 'PKICELRole', 'PKIConfig', 'PKIACMEConfig', 'PKIAutoTidy'}
                if tier == 'key-transfer':
                    expected = {'SecretsMount', 'PKIKey', 'PKIIssuer', 'PKIConfig', 'PKIRole'}
                self.assertEqual({kind for kind, _ in seen}, expected)

    def test_child_references_and_cluster_urls_never_target_root(self):
        lab = scenarios.lab
        lab.select_tenant('child')
        with patch.object(lab, 'apply') as apply, patch.object(lab, 'wait_ready'):
            for obj in scenarios.examples('advanced'):
                scenarios.install(obj)
        rendered = {call.args[0]['metadata']['name']: call.args[0]['spec'] for call in apply.call_args_list}
        self.assertTrue(all(spec['openbaoNamespace'] == 'lab-pki' for spec in rendered.values()))
        issuer = rendered['child-demo-intermediate']
        self.assertEqual(issuer['key']['existing']['keyRef']['name'], 'child-demo-issuing-key')
        self.assertEqual(issuer['signer']['issuerRef']['name'], 'child-demo-ca-root')
        self.assertEqual(rendered['child-demo-server']['issuer']['issuerRef']['name'], 'child-demo-intermediate')
        config = rendered['child-demo-ca-settings']
        self.assertEqual(config['issuers']['default']['issuerRef']['name'], 'child-demo-intermediate')
        self.assertTrue(all(url.endswith('/v1/lab-pki/demo-issuing') for url in config['cluster'].values()))

    def test_cel_denial_is_not_a_generic_server_error(self):
        with patch.object(scenarios, 'verify_leaf'):
            self.bao.request.side_effect = [(200, {}), (500, {'errors': ['backend failed']})]
            with self.assertRaisesRegex(RuntimeError, 'CEL denial reason'):
                self.scenario.check_cel('root', 'issuer')
            denied = {'errors': ['workload identity or lifetime denied']}
            self.bao.request.side_effect = [(200, {}), (500, denied), (400, denied)]
            self.scenario.check_cel('root', 'issuer')

    def test_role_deletion_checks_openbao_before_restoring(self):
        for tier, code in [('simple', 404), ('advanced', 200)]:
            role = next(obj for obj in scenarios.examples(tier) if obj['kind'] == 'PKIRole')
            state = {'data': {'allowed_domains': role['spec']['allowedDomains']}}
            with self.subTest(tier=tier), patch.object(scenarios.lab, 'kubectl'), patch.object(scenarios, 'install') as restore:
                self.bao.request.side_effect = [(200, state), (200 if code == 404 else 404, state)]
                with self.assertRaisesRegex(RuntimeError, 'expected'):
                    self.scenario.role_lifecycle(role)
                restore.assert_not_called()
                self.bao.request.side_effect = [(200, state), (code, state), (200, state)]
                self.scenario.role_lifecycle(role)
                restore.assert_called_once_with(role)

    def test_mismatched_signing_key_is_rejected(self):
        self.bao.request.side_effect = [(200, {'data': {'key_id': 'key'}}),
                                        (200, {'data': {'key_id': 'other'}}), (200, {})]
        with patch.object(scenarios, 'status', side_effect=[{'id': 'key'}, {'keyID': 'key'}]):
            with self.assertRaisesRegex(RuntimeError, 'reuse the declared key'):
                self.scenario.check_ca()

    def test_leaf_checks_hostname_issuer_and_ttl(self):
        import test_pki

        class Chain(test_pki.PKITrustTest):
            pass

        self.addCleanup(Chain.doClassCleanups)
        Chain.setUpClass()
        root = Chain.root.decode()
        intermediate = Chain.intermediate.decode()
        leaf = {'certificate': (Chain.directory / 'leaf.crt').read_text(), 'issuing_ca': intermediate}
        scenarios.verify_leaf(leaf, 'localhost', root, intermediate, ttl=2*86400, ip='192.0.2.42')
        with self.assertRaises(subprocess.CalledProcessError):
            scenarios.verify_leaf(leaf, 'localhost', root, intermediate, ttl=2*86400, ip='192.0.2.43')
        with self.assertRaisesRegex(RuntimeError, 'validity'):
            scenarios.verify_leaf(leaf, 'localhost', root, intermediate, ttl=600)
        with self.assertRaisesRegex(RuntimeError, 'unexpected signing CA'):
            scenarios.verify_leaf({**leaf, 'issuing_ca': root}, 'localhost', root, intermediate, ttl=2*86400)

    def test_fixed_dates_reuse_immutable_ca_and_refresh_role(self):
        from datetime import datetime, timezone

        expiry = datetime.now(timezone.utc).replace(microsecond=0) + scenarios.timedelta(days=7)
        timestamp = expiry.strftime('%Y-%m-%dT%H:%M:%SZ')
        self.bao.request.return_value = (200, {'data': {'certificate': 'fixture'}})
        with patch.object(scenarios.lab, 'kubectl', return_value=timestamp.encode()), \
                patch.object(scenarios, 'install') as install, patch.object(scenarios, 'verify_leaf'), \
                patch.object(scenarios, 'validity', return_value=(0, expiry.timestamp())):
            with self.assertRaisesRegex(RuntimeError, 'fixed leaf dates'):
                self.scenario.fixed_dates()
            issuer, role = [call.args[0]['spec'] for call in install.call_args_list]
            self.assertEqual(issuer['certificate']['notAfter'], timestamp)
            self.assertNotIn('ttl', issuer['certificate'])
            self.assertNotIn('ttl', role)
            self.assertLess(role['notBefore'], role['notAfter'])
            self.assertLess(role['notAfter'], timestamp)
