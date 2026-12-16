"""Check cross-tenant cert-manager boundaries with ephemeral CAs and simulated API responses."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('LAB_CONTEXT', 'kind-unit-test')
os.environ.setdefault('LAB_NAMESPACE', 'obco-lab')
os.environ.setdefault('LAB_CONNECTION', 'lab-openbao')
import pki
import test_pki
import protocols


class TenantTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(pki.select_tenant, 'root')

    def test_scoped_issuers_and_service_dns(self):
        for tenant, target in pki.TENANTS.items():
            pki.select_tenant(tenant)
            with patch.object(pki, 'apply') as apply, patch.object(pki, 'wait_ready'), \
                    patch.object(pki, 'kubectl', return_value=b'{"data":{"ca.crt":"test-ca"}}'):
                pki.up()
            objects = {c.args[0]['kind']: c.args[0] for c in apply.call_args_list}
            issuer = objects['Issuer']
            namespace = issuer['metadata']['namespace']
            self.assertEqual(issuer['spec']['vault']['namespace'], target)
            auth = objects['KubernetesAuthRole']['spec']
            self.assertEqual(auth['boundServiceAccountNamespaces'], [namespace])
            self.assertEqual(auth['audience'], 'vault://' + namespace + '/openbao')
            host = pki.service_host(namespace)
            self.assertIn(host, objects['Certificate']['spec']['dnsNames'])
            self.assertIn(host, objects['PKIRole']['spec']['allowedDomains'])

    def test_wrong_accounts_have_the_right_audience(self):
        for tenant, current in pki.TENANTS.items():
            pki.select_tenant(tenant)
            request = Mock(return_value=(403, None))
            with patch.object(pki, 'kubectl', return_value=b'fixture') as kube:
                pki.check_identity_boundaries(request, 'csr', 'fixture')
            calls = kube.call_args_list
            self.assertEqual(calls[1].args[4], 'default')
            audiences = [call.args[5] for call in calls[1:]]
            self.assertCountEqual(audiences, ['--audience=vault://obco-lab-pki-' + scope + '/openbao'
                                              for scope in pki.TENANTS])
            targets = [call.args[3] for call in request.call_args_list if call.args[0].startswith('pki-')]
            self.assertCountEqual(targets, [t for t in pki.TENANTS.values() if t != current])

    def test_only_a_role_rejection_proves_negative_issuance(self):
        host = 'foreign.svc'
        for message in ('common name foreign.svc not allowed by this role', 'unreachable', 'wrong host'):
            status = {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Failed', 'message': message}]}
            with patch.object(pki, 'kubectl', side_effect=[b'request/negative', json.dumps({'status': status}), b'']) as kube:
                if message.startswith('common name'):
                    pki.check_denied_request('csr', host)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'without the expected DNS rejection'):
                        pki.check_denied_request('csr', host)
                self.assertIn('delete', kube.call_args_list[-1].args)

    def test_incomplete_issuance_stops_before_revocation(self):
        api = Mock()
        with self.assertRaisesRegex(RuntimeError, 'Incomplete cert-manager revocation'):
            protocols.revoke_retired_leaves(api, {}, {})
        api.raw.assert_not_called()

    def test_replacement_and_retired_certificates_require_the_right_signed_crl(self):
        class Chain(test_pki.PKITrustTest):
            pass

        self.addCleanup(Chain.doClassCleanups)
        Chain.setUpClass()
        root = Chain.directory
        chains, retired, crls = {}, {}, {}
        for tenant in pki.TENANTS:
            issuer = tenant + '-intermediate'
            Chain.certificate(issuer, 'root', ca=True)
            Chain.certificate(tenant + '-current', issuer)
            Chain.certificate(tenant + '-old', issuer)
            chains[tenant] = Chain.root, (root / (tenant + '-current.crt')).read_bytes() + (root / (issuer + '.crt')).read_bytes()
            retired[tenant] = (root / (tenant + '-old.crt')).read_bytes()
            (root / 'index').write_text('')
            (root / 'ca.conf').write_text(
                '[ca]\ndefault_ca=issuer\n[issuer]\ndatabase=index\ndefault_md=sha256\ndefault_crl_days=1\n'
                f'certificate={issuer}.crt\nprivate_key={issuer}.key\n')
            protocols.run('openssl', 'ca', '-config', 'ca.conf', '-revoke', tenant + '-old.crt', cwd=root)
            crls[tenant] = protocols.run('openssl', 'ca', '-config', 'ca.conf', '-gencrl', cwd=root)
        with patch.object(pki, 'kubectl', return_value=b'{"data":{"ca.crt":"test-ca"}}'), \
                patch.object(protocols.ssl, 'create_default_context'), \
                patch.object(protocols.identity, 'read_secret', return_value={'token': 'fixture'}), \
                patch.object(protocols.urllib.request, 'build_opener') as opener:
            api = protocols.API(8200)
            open_request = opener.return_value.open
            response = MagicMock()
            response.__enter__.return_value.read.side_effect = [
                reply for tenant in pki.TENANTS for reply in (b'', b'', crls[tenant])]
            open_request.return_value = response
            protocols.revoke_retired_leaves(api, chains, retired)
        requests = [c.args[0] for c in open_request.call_args_list]
        expected = [(namespace, '/v1/pki-intermediate/' + op) for namespace in pki.TENANTS.values()
                    for op in ('revoke', 'crl/rotate', 'crl/pem')]
        self.assertEqual([(req.get_header('X-vault-namespace', ''), req.selector) for req in requests], expected)
        with self.assertRaisesRegex(RuntimeError, 'retired cert-manager leaf'):
            protocols.check_tenant_crls(chains, dict(retired, root=chains['root'][1]), crls)
        with self.assertRaisesRegex(RuntimeError, 'Unexpected CRL trust'):
            protocols.check_tenant_crls(chains, retired, dict(crls, child=crls['root']))

    def test_all_tenant_pairs_reject_foreign_trust(self):
        class Chain(test_pki.PKITrustTest):
            pass

        self.addCleanup(Chain.doClassCleanups)
        Chain.setUpClass()
        chains = {}
        for tenant in pki.TENANTS:
            Chain.certificate(tenant + '-ca')
            Chain.certificate(tenant + '-int', tenant + '-ca', ca=True)
            Chain.certificate(tenant + '-cert', tenant + '-int')
            ca, intermediate, leaf = [(Chain.directory / (tenant + suffix + '.crt')).read_bytes()
                                      for suffix in ('-ca', '-int', '-cert')]
            chains[tenant] = ca, leaf + intermediate
        pki.verify_tenant_trust(chains)
        chains['child2'] = chains['child']
        with self.assertRaisesRegex(RuntimeError, 'Unexpected trust'):
            pki.verify_tenant_trust(chains)
