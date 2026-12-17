"""Use independent ephemeral OpenSSL issuers for the combined lab's trust matrix."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tenant_pki as pki


class TenantPKITest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(pki._authorities.clear)

    def test_examples_are_ordered_and_tenant_scoped(self):
        with patch.object(pki.identity, 'apply') as apply, patch.object(pki.identity, 'wait_ready') as wait:
            pki.setup()
        self.assertEqual(wait.call_args_list, apply.call_args_list)
        mounts, issuers, roles = [call.args[0] for call in apply.call_args_list]
        for tenant, mount, issuer, role in zip(pki.TENANTS, mounts, issuers, roles[::2]):
            for obj in (mount, issuer, role):
                self.assertEqual(obj['spec'].get('openbaoNamespace'), None if tenant == 'root' else 'lab-' + tenant)
            self.assertEqual(mount['spec']['path'], 'team-pki')
            self.assertEqual(role['spec']['issuer']['issuerRef']['name'], issuer['metadata']['name'])
            self.assertEqual(role['spec']['allowedDomains'], [pki._host(tenant)])

        for tenant, role in zip(pki.TENANTS, roles[1::2]):
            self.assertTrue(role['spec']['allowedDomainsTemplate'])
            self.assertEqual(role['spec']['allowedDomains'], ['{{identity.entity.id}}.' + tenant + '.example.test'])

    def test_admin_access_fails_closed(self):
        bao = Mock()
        bao.request.return_value = (200, {})
        with self.assertRaisesRegex(RuntimeError, 'expected 403'):
            pki.issue(bao, 'alpha', 'fixture')

    def test_signed_csr_and_all_six_wrong_ca_pairs(self):
        certs = {}
        for tenant in pki.TENANTS:
            with tempfile.TemporaryDirectory() as tmp:
                def openssl(*args, data=None):
                    return subprocess.check_output(['openssl', *args], cwd=tmp, input=data,
                                                   text=True, stderr=subprocess.PIPE)

                ca = openssl('req', '-new', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                             '-nodes', '-keyout', 'ca.key', '-subj', f'/CN={tenant} CA',
                             '-addext', 'basicConstraints=critical,CA:TRUE')
                (Path(tmp) / 'ca.pem').write_text(ca)
                entity = '03e19906-8373-49e1-9b41-2089887f0594'
                if tenant != 'root':
                    entity += '.Ab39Zx'
                outcomes = []

                def request(scope, method, path, payload, token):
                    self.assertEqual((scope, token), (tenant, 'fixture'))
                    if path == 'team-pki/config/issuers':
                        return 403, {}
                    if path == 'team-pki/issuer/team-ca':
                        return 200, {'data': {'certificate': ca}}
                    if path == 'auth/token/lookup-self':
                        return 200, {'data': {'entity_id': entity}}
                    self.assertEqual(method, 'POST')
                    host = {'team-pki/sign/workload': pki._host(tenant),
                            'team-pki/sign/entity': f'{entity}.{tenant}.example.test'}[path]
                    (Path(tmp) / 'ext').write_text('subjectAltName=DNS:' + host + '\n')
                    csr = payload['csr']
                    if host not in openssl('req', '-subject', '-noout', data=csr):
                        outcomes.append((path, 400))
                        return 400, {}
                    outcomes.append((path, 200))
                    if tenant in certs:
                        return 200, {'data': {'certificate': certs[tenant], 'issuing_ca': ca}}
                    leaf = openssl('x509', '-req', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial',
                                   '-extfile', 'ext', data=csr)
                    return 200, {'data': {'certificate': leaf, 'issuing_ca': ca}}

                certs[tenant] = pki.issue(Mock(request=request), tenant, 'fixture')
                self.assertEqual(outcomes, [('team-pki/sign/' + role, status)
                                            for role in ('workload', 'entity') for status in (200, 400)])
                with self.assertRaisesRegex(RuntimeError, 'does not match the submitted CSR'):
                    pki.issue(Mock(request=request), tenant, 'fixture')
        pki.verify_isolation(certs)
        pki._authorities['beta'] = pki._authorities['alpha']
        with self.assertRaisesRegex(RuntimeError, 'alpha leaf.*beta CA'):
            pki.verify_isolation(certs)
