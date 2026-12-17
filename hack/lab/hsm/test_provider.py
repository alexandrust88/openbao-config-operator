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
    def test_outage_requires_a_provider_error_and_a_working_control(self):
        for message in ('PKCS11 CKR_DEVICE_ERROR', 'rpc error: code = DeadlineExceeded desc = context deadline exceeded'):
            with self.subTest(message=message):
                call = MagicMock(return_value={'signature': 'vault:v1:control'})
                exercise.check_outage(call, 'root', 'mount', 500, {'errors': [message]})
                self.assertEqual(call.call_args.args[2], 'mount/sign/outage-control')
        for status, response in [(200, {}), (503, {'errors': ['no leader']}), (500, {}),
                                 (500, {'errors': ['internal error']}),
                                 (400, {'errors': ['signing key not found']}),
                                 (500, {'errors': ['CKR_DEVICE_ERROR'], 'data': {'signature': 'unexpected'}})]:
            with self.subTest(status=status), self.assertRaises(exercise.HarnessError):
                exercise.check_outage(MagicMock(), 'alpha', 'mount', status, response)
        with self.assertRaises(exercise.HarnessError) as rejected:
            exercise.check_outage(MagicMock(), 'alpha', 'mount', 500, {'errors': ['internal error: private detail']})
        self.assertIn('category=internal error', str(rejected.exception))
        self.assertNotIn('private detail', str(rejected.exception))
        with self.assertRaises(exercise.HarnessError):
            exercise.check_outage(MagicMock(return_value={}), 'root', 'mount', 500,
                                  {'errors': ['context deadline exceeded']})

    def test_outage_requires_independent_pkcs11_confirmation(self):
        with patch.object(provider, 'execute', side_effect=provider.lab.KubectlError([], 'CKR_DEVICE_ERROR')):
            provider.confirm_outage('', 'pkcs11-tool ')
        for outcome in ['', provider.lab.KubectlError([], 'kubectl failed')]:
            with patch.object(provider, 'execute', side_effect=[outcome]), self.assertRaises(exercise.HarnessError):
                provider.confirm_outage('', 'pkcs11-tool ')

    def test_plugin_environment_is_explicit_and_hcl_escaped(self):
        result = provider.plugin_config('test', '/usr/lib/provider.so', ['CONFIG=a"b\\c'], 'a' * 64)
        self.assertIn('CONFIG=a\\"b\\\\c', result)
        self.assertIn('plugin_auto_download = false', result)
        self.assertIn('sha256sum = "' + 'a' * 64 + '"', result)

    def test_plugin_hash_comes_from_the_built_image(self):
        digest = '0123456789abcdef' * 4
        with patch.dict(provider.os.environ, {'LAB_PKCS11_PLUGIN_SHA': digest}):
            self.assertEqual(provider.plugin_sha(), digest)
        for value in (None, '', digest.upper(), digest[:-1], digest + '  /plugins/pkcs11'):
            environment = {} if value is None else {'LAB_PKCS11_PLUGIN_SHA': value}
            with patch.dict(provider.os.environ, environment, clear=True), self.assertRaises(exercise.HarnessError):
                provider.plugin_sha()

    def test_provider_check_selects_keys_by_id_and_keeps_pin_out_of_argv(self):
        scripts = []
        with patch.object(provider, 'execute', side_effect=lambda script: scripts.append(script) or ''):
            provider.provider_check('PREFIX; ', 'pkcs11-tool --pin env:HSM_PIN ')
        operations = {'--sign': '--id 02', '--verify': '--id 02', '--encrypt': '--id 01', '--decrypt': '--id 01'}
        for operation, selector in operations.items():
            script = next(script for script in scripts if operation + ' ' in script)
            self.assertIn(selector, script)
            self.assertNotIn('--label', script)
        self.assertTrue(scripts[-1].startswith('cmp -s /tmp/hsm-plain /tmp/hsm-decrypted'))

    def test_diagnostics_only_report_known_provider_reasons(self):
        untrusted = 'CKR_PRIVATE_FIXTURE sensitive key material not found'
        error = provider.lab.KubectlError(('exec',), untrusted)
        self.assertEqual(provider.pkcs11_reason(error), 'no PKCS#11 reason reported')
        for detail, suffix in [(untrusted, ''), ('CKR_USER_NOT_LOGGED_IN', ' (CKR_USER_NOT_LOGGED_IN)'),
                               ('no objects found', ' (no objects found)')]:
            with self.assertRaises(exercise.HarnessError) as raised:
                exercise.check_response(400, {'errors': ['private payload ' + detail]}, 'POST', 'keys/aes', (200,))
            self.assertEqual(str(raised.exception), 'POST keys/aes: unexpected HTTP 400' + suffix)

    def test_http_success_cannot_mask_provider_errors(self):
        for result in (None, [], {'errors': ['plugin failure']}, {'data': 'invalid'}):
            with self.subTest(result=result), self.assertRaises(exercise.HarnessError):
                exercise.check_response(200, result, 'POST', 'keys/aes', (200, 204))
        self.assertEqual(exercise.check_response(204, {}, 'POST', 'keys/aes', (200, 204)), {})

    def test_negative_checks_reject_mixed_results(self):
        for result in ({'errors': ['missing grant', 'other']}, {'errors': ['missing grant'], 'data': {'id': 1}},
                       {'errors': 'missing grant'}, {'errors': [None]}):
            with self.assertRaises(exercise.HarnessError):
                exercise.check_response(403, result, 'POST', 'keys/denied', (400, 403), 'missing grant')
        with self.assertRaises(exercise.HarnessError):
            exercise.check_response(404, {'data': {'key_id': 'still-present'}}, 'GET', 'keys/aes', (404,))

    def test_provider_failure_reports_step_and_pkcs11_code_only(self):
        stderr = ('Using decrypt algorithm AES-ECB\nerror: PKCS11 function C_DecryptInit failed: '
                  'rv = CKR_KEY_FUNCTION_NOT_PERMITTED (0x68)\nAborting.\npin=sensitive-value\n')
        failure = provider.lab.KubectlError(('-n', 'openbao', 'exec'), stderr)
        with patch.object(provider, 'execute', side_effect=['', '', '', failure]):
            with self.assertRaises(exercise.HarnessError) as raised:
                provider.provider_check('', '')
        self.assertEqual(str(raised.exception), 'PKCS#11 AES-ECB decrypt failed: CKR_KEY_FUNCTION_NOT_PERMITTED')
        missing = provider.lab.KubectlError(('exec',), 'error: Private key not found\nAborting.\n')
        with patch.object(provider, 'execute', side_effect=missing):
            with self.assertRaisesRegex(exercise.HarnessError, 'ECDSA sign failed: Private key not found$'):
                provider.provider_check('', '')
        mismatch = provider.lab.KubectlError(('exec',), '')
        with patch.object(provider, 'execute', side_effect=['', '', '', '', mismatch]):
            with self.assertRaisesRegex(exercise.HarnessError, 'different plaintext'):
                provider.provider_check('', '')

    def test_incorrect_pin_must_fail_with_pin_incorrect(self):
        def rejected(stderr):
            return provider.lab.KubectlError(('exec',), stderr)
        for first, message in [('', 'accepted an incorrect PIN'),
                               (rejected('error: PKCS11 function C_Login failed: rv = CKR_TOKEN_NOT_PRESENT'), 'CKR_TOKEN_NOT_PRESENT')]:
            with patch.object(provider, 'execute', side_effect=[first, '']), self.assertRaisesRegex(exercise.HarnessError, message):
                provider.check_pins('', 'pkcs11-tool ')
        scripts = []
        def run(script):
            scripts.append(script)
            if len(scripts) == 1:
                raise rejected('error: PKCS11 function C_Login failed: rv = CKR_PIN_INCORRECT (0xa0)')
            return ''
        with patch.object(provider, 'execute', side_effect=run):
            provider.check_pins('PREFIX; ', 'pkcs11-tool --pin env:HSM_PIN ')
        self.assertIn('HSM_PIN=$(openssl rand -hex 16) pkcs11-tool', scripts[0])
        self.assertNotIn('HSM_PIN=$(openssl', scripts[1])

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

            def request(tenant, method, path, body, token, *, timeout=30):
                self.assertEqual(timeout, 30)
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
                 patch.object(exercise.lab, 'apply', side_effect=capture), patch.object(exercise.lab, 'wait_ready') as wait_ready, \
                 patch.object(exercise.lab, 'forward'), patch.object(exercise.lab, 'Bao', return_value=bao), \
                 patch.object(exercise, 'subject_key_id', return_value='fixture'), patch.object(exercise.subprocess, 'run'):
                with self.assertRaises(CapturedRole):
                    exercise.run('test', {}, b'public', lambda: None, lambda: None, signing_options=options)
            batches = [[obj['kind'] for obj in call.args[0]] for call in wait_ready.call_args_list]
            self.assertLess(next(i for i, batch in enumerate(batches) if 'PKIKey' in batch),
                            next(i for i, batch in enumerate(batches) if 'PKIIssuer' in batch))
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
