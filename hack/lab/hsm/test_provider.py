#!/usr/bin/env python3
"""Offline checks for HSM config boundaries and single-node raft sequencing."""
from pathlib import Path
import sys
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provider
import exercise


class HSMConfigTests(unittest.TestCase):
    def test_plugin_environment_is_explicit_and_hcl_escaped(self):
        result = provider.plugin_config('test', '/usr/lib/provider.so', ['CONFIG=a"b\\c'], 'amd64')
        self.assertIn('CONFIG=a\\"b\\\\c', result)
        self.assertIn('plugin_auto_download = false', result)
        self.assertIn(provider.PLUGIN_SHA['amd64'], result)
        with self.assertRaises(KeyError):
            provider.plugin_config('test', '/lib.so', [], 'unknown')

    def test_child_external_key_spec_and_orphan(self):
        obj = exercise.managed('hsm', 'alpha', 'TransitKey', 'key', {'externalKeyRef': 'hsm:signing'}, 'Orphan')
        self.assertEqual(obj['spec']['openbaoNamespace'], 'lab-alpha')
        self.assertEqual(obj['spec']['deletionPolicy'], 'Orphan')
        self.assertNotIn('openbaoNamespace', exercise.managed('hsm', 'root', 'PKIKey', 'key', {})['spec'])

    def test_destructive_consumers_explicitly_approve_deletion(self):
        for kind in ('TransitKey', 'PKIKey', 'PKIIssuer'):
            obj = exercise.managed('hsm', 'root', kind, 'delete', {})
            self.assertEqual(obj['metadata']['annotations']['obco.dev/allow-destructive-delete'], 'true')
            orphan = exercise.managed('hsm', 'root', kind, 'orphan', {}, 'Orphan')
            self.assertNotIn('annotations', orphan['metadata'])

    def test_remove_members_before_scaling_local_store(self):
        events = []
        bao = MagicMock()
        bao.request.side_effect = lambda *args: (events.append(('remove', args[3]['server_id'])) or (204, {}))
        with patch.object(provider.lab, 'read_secret', return_value={'token': 'sensitive'}), \
             patch.object(provider.lab, 'forward'), patch.object(provider, 'wait_active'), patch.object(provider.lab, 'Bao', return_value=bao), \
             patch.object(provider.lab, 'kube', side_effect=lambda *args: events.append(('kube', args))):
            provider.single_node()
        self.assertEqual(events[0], ('remove', 'openbao-2'))
        self.assertIn('--replicas=2', events[1][1])
        self.assertEqual(events[3], ('remove', 'openbao-1'))
        self.assertIn('--replicas=1', events[4][1])

    def test_pki_consumers_match_provider_signature_mode(self):
        class CapturedRole(Exception):
            pass

        for options, expected in [({'signature_algorithm': 'pss'}, True), ({}, None)]:
            captured = []

            def capture(objects):
                captured.extend(objects)
                if any(obj['kind'] == 'PKIRole' for obj in objects):
                    raise CapturedRole()

            def request(tenant, method, path, body, token):
                if '/keys/aes' in path:
                    return 200, {'data': {'type': 'external-key', 'keys': {'1': 'test-root:aes'}}}
                if '/key/provider-key' in path:
                    return 200, {'data': {'key_id': 'fixture', 'subject_key_id': 'fixture'}}
                if '/encrypt/' in path:
                    return 200, {'data': {'ciphertext': 'fixture'}}
                if '/decrypt/' in path:
                    return 200, {'data': {'plaintext': exercise.base64.b64encode(b'independent PKCS11 external-key regression').decode()}}
                if '/sign/' in path:
                    return 200, {'data': {'signature': 'vault:v1:YWJj'}}
                if '/issuer/' in path:
                    return 200, {'data': {'certificate': 'fixture'}}
                return 204, {}

            bao = MagicMock()
            bao.request.side_effect = request
            with patch.object(exercise.lab, 'read_secret', return_value={'token': 'fixture'}), \
                 patch.object(exercise.lab, 'apply', side_effect=capture), patch.object(exercise.lab, 'wait_ready'), \
                 patch.object(exercise.lab, 'forward'), patch.object(exercise.lab, 'Bao', return_value=bao), \
                 patch.object(exercise, 'subject_key_id', return_value='fixture'), patch.object(exercise.subprocess, 'run'):
                with self.assertRaises(CapturedRole):
                    exercise.run('test', {}, b'public', lambda: None, lambda: None, signing_options=options)
            issuer = next(obj for obj in captured if obj['kind'] == 'PKIIssuer')['spec']['certificate']
            role = next(obj for obj in captured if obj['kind'] == 'PKIRole')['spec']
            for spec in (issuer, role):
                self.assertEqual(spec.get('usePSS'), expected)
                self.assertEqual(spec.get('signatureBits'), 256 if expected else None)

    def test_public_key_identifier_matches_openssl_rsa_and_ec(self):
        for algorithm, option in [('RSA', 'rsa_keygen_bits:2048'), ('EC', 'ec_paramgen_curve:P-256')]:
            with tempfile.TemporaryDirectory() as directory:
                key = str(Path(directory) / 'key.pem')
                subprocess.run(['openssl', 'genpkey', '-algorithm', algorithm, '-pkeyopt', option, '-out', key], check=True, capture_output=True)
                public = subprocess.run(['openssl', 'pkey', '-in', key, '-pubout', '-outform', 'DER'], check=True, capture_output=True).stdout
                cert = subprocess.run(['openssl', 'req', '-new', '-x509', '-key', key, '-subj', '/CN=offline', '-addext', 'subjectKeyIdentifier=hash'], check=True, capture_output=True).stdout
                text = subprocess.run(['openssl', 'x509', '-noout', '-ext', 'subjectKeyIdentifier'], input=cert, check=True, capture_output=True).stdout.decode()
                expected = text.splitlines()[-1].strip().replace(':', '').lower()
                self.assertEqual(exercise.subject_key_id(public), expected)

    def test_malformed_provider_der_is_rejected(self):
        for malformed in [b'', b'0', b'0\x80', b'0\x81', b'0\x020\x00']:
            with self.assertRaises(RuntimeError):
                exercise.subject_key_id(malformed)

    def test_missing_reference_requires_specific_current_generation_error(self):
        obj = exercise.managed('test', 'root', 'TransitKey', 'missing', {})
        for message, passes in [('failed to fetch external key: key "test-root:missing" does not exist', True),
                                ('external plugin login failed', False),
                                ('key "different:missing" does not exist', False)]:
            current = {'metadata': {'generation': 2}, 'status': {'conditions': [
                {'type': 'Ready', 'status': 'False', 'observedGeneration': 2, 'message': message}]}}
            with patch.object(exercise.lab, 'kube', return_value=json.dumps(current)):
                if passes:
                    exercise.assert_not_ready(obj, 'test-root:missing')
                else:
                    with self.assertRaisesRegex(RuntimeError, 'unrelated reason'):
                        exercise.assert_not_ready(obj, 'test-root:missing')

    def test_deleted_pki_reference_accepts_only_specific_server_error(self):
        for kind in ('issuer', 'key'):
            path = 'hsm-pki/' + kind + '/deleted'
            missing = {'errors': [f'unable to find PKI {kind} for reference: deleted']}
            self.assertEqual(exercise.check_response(500, missing, 'GET', path, (404, 500)), {})
            wrapped = {'errors': ['1 error occurred:\n\t* ' + missing['errors'][0] + '\n\n']}
            self.assertEqual(exercise.check_response(500, wrapped, 'GET', path, (404, 500)), {})
            self.assertEqual(exercise.check_response(404, {}, 'GET', path, (404, 500)), {})
            for status, response in [(200, {}), (403, {}), (400, missing),
                                     (500, {'errors': ['permission denied']}),
                                     (500, {'errors': ['2 errors occurred:\n\t* ' + missing['errors'][0] + '\n\t* permission denied\n\n']}),
                                     (500, {'errors': [missing['errors'][0], 'permission denied']}),
                                     (500, {'errors': [missing['errors'][0] + '-other']}),
                                     (500, {'errors': [f'unable to find PKI {kind} for reference: other']})]:
                with self.assertRaises(exercise.HarnessError):
                    exercise.check_response(status, response, 'GET', path, (404, 500))
        with self.assertRaises(exercise.HarnessError):
            exercise.check_response(500, {'errors': ['not found']}, 'GET', 'transit/keys/aes', (404,))

    def test_runtime_is_ci_only(self):
        with patch.dict(provider.os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'GitHub Actions'):
                provider.main('softhsm')


if __name__ == '__main__':
    unittest.main()
