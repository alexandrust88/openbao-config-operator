"""Offline trust probes exercise real TLS handshakes without Kubernetes or containers."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('LAB_CONTEXT', 'kind-unit-test')
os.environ.setdefault('LAB_NAMESPACE', 'obco-lab')
os.environ.setdefault('LAB_CONNECTION', 'lab-openbao')
from test_pki import PKITrustTest
import pki
import protocols
from protocols import client_check


class ProbeJobTest(unittest.TestCase):
    def test_failed_job_stops_without_waiting_for_complete_and_cleans_up(self):
        calls = []

        def kubectl(*args):
            calls.append(args)
            if 'get' in args and 'pods' in args:
                return b'{"items":[{"status":{"containerStatuses":[{"state":{"terminated":{"exitCode":17,"message":"private-key-material"}}}]}}]}'
            if 'get' in args:
                return b'{"status":{"conditions":[{"type":"Failed","status":"True"}]}}'
            return b''

        with patch.object(protocols.identity, 'apply'), patch.object(protocols.lab, 'apply'), \
             patch.object(protocols.lab, 'kubectl', side_effect=kubectl), patch.object(protocols.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, r'Job failed: probe; container exit codes: \[17\]$'):
                protocols.job('probe', 'fixture', 'exit 1', {})
        sleep.assert_not_called()
        self.assertTrue(any('secret' in call and 'delete' in call for call in calls))
        self.assertFalse(any('logs' in call for call in calls))


class ACMEMountTest(unittest.TestCase):
    def test_acme_headers_are_declared_before_nonce_probe(self):
        api = Mock()
        api.require_acme_nonce.side_effect = RuntimeError('nonce probe reached')
        with patch.object(protocols.lab, 'resource') as resource, patch.object(protocols.lab, 'wait_ready'):
            with self.assertRaisesRegex(RuntimeError, 'nonce probe reached'):
                protocols.acme(api)
        kind, _, spec = resource.call_args_list[0].args[1:]
        self.assertEqual(kind, 'SecretsMount')
        self.assertEqual(set(spec['allowedResponseHeaders']), {'Last-Modified', 'Replay-Nonce', 'Link', 'Location'})
        api.require_acme_nonce.assert_called_once_with('pki-acme')


    def test_acme_uses_published_image_binary_outside_path(self):
        with patch.object(protocols.lab, 'resource'), patch.object(protocols.lab, 'wait_ready'), \
             patch.object(protocols.lab, 'apply'), \
             patch.object(protocols.lab, 'kubectl', return_value=b'{"data":{"ca.crt":"test-ca"}}'), \
             patch.object(protocols, 'job', side_effect=RuntimeError('job submitted')) as job:
            with self.assertRaisesRegex(RuntimeError, 'job submitted'):
                protocols.acme(Mock())
        name, image, script, files, ports = job.call_args.args
        self.assertEqual(name, 'pki-acme')
        self.assertEqual(image, protocols.LEGO_IMAGE)
        self.assertTrue(script.splitlines()[1].startswith('/lego run --path=/work/lego --server=https://'))
        self.assertIn('--http.address=:8080', script)
        self.assertIn('--key-type=EC256', script)
        self.assertIn('--enable-cn', script)
        self.assertEqual(files, {'bao-ca.pem': 'test-ca'})
        self.assertEqual(ports, [{'containerPort': 8080}])


class TLSClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        PKITrustTest.setUpClass()
        cls.addClassCleanup(PKITrustTest.doClassCleanups)
        cls.directory = PKITrustTest.directory
        cls.leaf = {'certificate': (cls.directory / 'leaf.crt').read_text(),
                    'private_key': (cls.directory / 'leaf.key').read_text(),
                    'ca_chain': [(cls.directory / 'intermediate.crt').read_text()]}

    def test_expected_root_accepts_real_handshake(self):
        client_check(self.leaf, (self.directory / 'root.crt').read_text())

    def test_removed_root_rejects_real_handshake(self):
        client_check(self.leaf, (self.directory / 'unrelated.crt').read_text(), False)

    def test_mismatched_expectation_fails(self):
        with self.assertRaisesRegex(RuntimeError, 'trust result'):
            client_check(self.leaf, (self.directory / 'root.crt').read_text(), False)

    def test_child_references_are_scoped_without_mutating_spec(self):
        spec = {'mountPath': 'pki', 'signer': {'issuerRef': {'name': 'root'}}}
        with patch.object(pki, 'apply') as apply:
            pki.select_tenant('child')
            try:
                pki.resource('secrets', 'PKIIssuer', 'intermediate', spec)
            finally:
                pki.select_tenant('root')
        result = apply.call_args.args[0]
        self.assertEqual(result['spec']['openbaoNamespace'], 'lab-pki')
        self.assertEqual(result['spec']['signer']['issuerRef']['name'], 'child-root')
        self.assertEqual(spec['signer']['issuerRef']['name'], 'root')


class StepIssuerTest(unittest.TestCase):
    def invoke(self, mapping):
        api = Mock()
        api.call.side_effect = [{'csr': 'generated-csr', 'key_id': 'new-key'}, {'mapping': mapping}]
        with patch.object(protocols, 'mount'), patch.object(protocols, 'job', return_value='signed-chain'), \
                patch.object(protocols.lab, 'resource') as resource, patch.object(protocols.lab, 'wait_ready'), \
                patch.object(protocols, 'issue', side_effect=RuntimeError('issuance reached')) as issue:
            try:
                protocols.step_intermediate(api)
            except RuntimeError as error:
                return str(error), resource, issue
        self.fail('Expected the probe to stop before certificate verification')

    def test_role_selects_new_key_issuer_instead_of_old_default(self):
        error, resource, issue = self.invoke({'old-default': 'old-key', 'new-issuer': 'new-key', 'root': ''})
        self.assertEqual(error, 'issuance reached')
        self.assertEqual(resource.call_args.args[3]['issuer'], {'issuerName': 'new-issuer'})
        issue.assert_called_once()

    def test_missing_or_ambiguous_issuer_mapping_stops_issuance(self):
        for mapping in ({}, {'old-default': 'old-key'}, {'first': 'new-key', 'second': 'new-key'}):
            with self.subTest(mapping=mapping):
                error, resource, issue = self.invoke(mapping)
                self.assertIn('exactly one issuer', error)
                resource.assert_not_called()
                issue.assert_not_called()


if __name__ == '__main__':
    unittest.main()
