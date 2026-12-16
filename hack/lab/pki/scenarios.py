"""Apply the public PKI manifests and verify the resulting OpenBao objects and certificates."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile

import identity
import pki as lab

EXAMPLES = identity.ROOT / 'examples/kind/pki'
HOST = 'api.apps.example.test'
MOUNT = 'demo-issuing/'


def examples(tier):
    yq = os.environ.get('YQ') or str(identity.ROOT / 'bin/yq')
    paths = sorted((EXAMPLES / tier).glob('*.yaml'))
    if not paths:
        raise RuntimeError(f'No PKI examples for {tier}')
    return json.loads(subprocess.check_output([yq, 'ea', '-o=json', '-I=0', '[.]', *paths]))


def install(obj):
    spec = {**obj['spec'], 'connectionRef': {**obj['spec']['connectionRef'], 'name': lab.connection}}
    if obj['kind'] == 'PKIConfig' and lab.BAO_NAMESPACE:
        spec['cluster'] = {field: url.replace('/v1/', f'/v1/{lab.BAO_NAMESPACE}/')
                           for field, url in spec['cluster'].items()}
    name = obj['metadata']['name']
    lab.resource(obj['apiVersion'].split('.')[0], obj['kind'], name, spec)
    lab.wait_ready(obj['kind'].lower(), name)


def status(kind, name):
    return json.loads(lab.kubectl('-n', lab.namespace, 'get', kind, lab.PREFIX + name, '-o', 'json'))['status']


def require(condition, label):
    if not condition:
        raise RuntimeError(f'PKI check failed in {lab.BAO_NAMESPACE or "root"}: {label}')


def validity(certificate):
    dates = subprocess.check_output(['openssl', 'x509', '-noout', '-dates'], input=certificate, text=True)
    return tuple(ssl.cert_time_to_seconds(line.split('=', 1)[1]) for line in dates.splitlines())


def verify_leaf(leaf, hostname, root, intermediate=None, ttl=900, urls=(), ip=None):
    with tempfile.TemporaryDirectory(prefix='obco-chain-') as tmp:
        directory = Path(tmp)
        ca = directory / 'ca.pem'
        cert = directory / 'cert.pem'
        ca.write_text(root)
        cert.write_text(leaf['certificate'])
        args = ['openssl', 'verify', '-no-CApath', '-CAfile', ca]
        if intermediate:
            issuer = directory / 'issuer.pem'
            issuer.write_text(intermediate)
            args.extend(['-untrusted', issuer])
        for option, value in [('-verify_hostname', hostname), ('-verify_ip', ip)]:
            if value:
                subprocess.run([*args, option, value, cert], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        start, end = validity(leaf['certificate'])
        # A normal role backdates NotBefore by 30 seconds. CEL uses the current instant.
        require(ttl - 2 <= end - start <= ttl + 32, 'unexpected certificate validity period')
        if urls:
            text = subprocess.check_output(['openssl', 'x509', '-in', cert, '-noout', '-text'], text=True)
            require(all(url in text for url in urls), 'missing CA, CRL or OCSP URL on leaf')
        if intermediate:
            require(ssl.PEM_cert_to_DER_cert(leaf['issuing_ca']) == ssl.PEM_cert_to_DER_cert(intermediate),
                    'unexpected signing CA')


class Scenario:
    def __init__(self, bao, token, tenant):
        self.bao, self.token, self.tenant = bao, token, tenant

    def request(self, path, payload=None, expected=200):
        method = 'POST' if payload is not None else 'GET'
        code, result = self.bao.request(self.tenant, method, path, payload, self.token)
        require(code == expected, f'{method} {path}: HTTP {code}, expected {expected}')
        return result.get('data') or {}

    def role_lifecycle(self, role):
        name = lab.PREFIX + role['metadata']['name']
        path = role['spec']['mountPath'] + '/roles/' + role['spec']['name']
        current = self.request(path)
        require(current.get('allowed_domains') == role['spec']['allowedDomains'], 'role domain')
        lab.kubectl('-n', lab.namespace, 'delete', 'pkirole', name, '--wait', '--timeout=120s')
        if role['spec']['deletionPolicy'] == 'Delete':
            self.request(path, expected=404)
        else:
            require(self.request(path) == current, 'orphaned role changed')
        install(role)
        require(self.request(path).get('allowed_domains') == current['allowed_domains'], 'role restoration')

    def simple(self):
        objects = examples('simple')
        for obj in objects:
            install(obj)
        ca = self.request('demo-pki/issuer/lab-root')
        leaf = self.request('demo-pki/issue/localhost', {'common_name': 'localhost'})
        verify_leaf(leaf, 'localhost', ca['certificate'])
        self.request('demo-pki/issue/localhost', {'common_name': 'invalid.example.test'}, 400)
        self.role_lifecycle(next(obj for obj in objects if obj['kind'] == 'PKIRole'))
        print('PASS: simple PKI issuance, validity, forbidden hostname and Delete lifecycle')

    def fixed_dates(self):
        def utc(value):
            return value.strftime('%Y-%m-%dT%H:%M:%SZ')

        _, issuer, role = examples('simple')
        name = 'demo-dates'
        issuer['metadata']['name'] = role['metadata']['name'] = name
        issuer['spec']['name'] = role['spec']['name'] = name
        # The certificate spec is immutable. Reuse its original deadline across lab reruns.
        existing = lab.kubectl('-n', lab.namespace, 'get', 'pkiissuer', name, '--ignore-not-found',
                               '-o', 'jsonpath={.spec.certificate.notAfter}')
        expiry = existing.decode().strip() or utc(datetime.now(timezone.utc) + timedelta(days=28))
        cert = issuer['spec']['certificate']
        del cert['ttl']
        cert.update(commonName='Fixed expiry CA', notAfter=expiry)
        install(issuer)
        ca = self.request('demo-pki/issuer/' + name)['certificate']
        require(validity(ca)[1] == datetime.strptime(expiry, '%Y-%m-%dT%H:%M:%SZ').replace(
            tzinfo=timezone.utc).timestamp(), 'fixed CA expiry')
        now = datetime.now(timezone.utc).replace(microsecond=0)
        start, end = now - timedelta(seconds=10), now + timedelta(minutes=10)
        spec = role['spec']
        spec['issuer']['issuerRef']['name'] = name
        del spec['ttl']
        spec.update(notBefore=utc(start), notAfter=utc(end))
        install(role)
        leaf = self.request('demo-pki/issue/' + name, {'common_name': 'localhost'})
        verify_leaf(leaf, 'localhost', ca, ttl=610)
        require(validity(leaf['certificate']) == (start.timestamp(), end.timestamp()), 'fixed leaf dates')
        print('PASS: absolute CA expiry and both leaf validity bounds')

    def check_ca(self):
        key = self.request(MOUNT + 'key/signing-key')
        intermediate = self.request(MOUNT + 'issuer/lab-intermediate')
        root = self.request('demo-ca/issuer/lab-root')
        key_id = status('pkikey', 'demo-issuing-key')['id']
        issuer = status('pkiissuer', 'demo-intermediate')
        require(key_id and key['key_id'] == intermediate['key_id'] == issuer['keyID'] == key_id,
                'intermediate must reuse the declared key')
        require('private_key' not in key and 'private_key' not in intermediate, 'internal key exposed')
        require(self.request(MOUNT + 'config/keys')['default'] == key_id, 'default key')
        require(self.request(MOUNT + 'config/issuers')['default'] == intermediate['issuer_id'] == issuer['id'],
                'default issuer')
        require(status('pkiissuer', 'demo-ca-root')['id'] == root['issuer_id'], 'root issuer')
        return root['certificate'], intermediate['certificate']

    def check_config(self):
        cluster = self.request(MOUNT + 'config/cluster')
        prefix = lab.BAO_NAMESPACE + '/' if lab.BAO_NAMESPACE else ''
        url = f'https://openbao-active.openbao.svc:8200/v1/{prefix}demo-issuing'
        require(cluster['path'] == cluster['aia_path'] == url, 'cluster and AIA paths')
        urls = self.request(MOUNT + 'config/urls')
        require(urls['enable_templating'] and urls['ocsp_servers'] == ['{{cluster_path}}/ocsp'], 'OCSP template')
        crl = self.request(MOUNT + 'config/crl')
        require(crl['auto_rebuild'] and crl['enable_delta'] and not crl['ocsp_disable'] and crl['expiry'] in ('48h', '48h0m0s'),
                'CRL renewal and OCSP')
        acme = self.request(MOUNT + 'config/acme')
        require(acme['enabled'] and acme['allowed_roles'] == ['server'] and
                acme['default_directory_policy'] == 'role:server', 'ACME role')
        tidy = self.request(MOUNT + 'config/auto-tidy')
        require(tidy['enabled'] and tidy['tidy_cert_store'] and tidy['tidy_revoked_certs'] and
                tidy['tidy_acme'] and tidy['tidy_expired_issuers'] and tidy['page_size'] == 1000 and
                tidy['interval_duration'] == 3600 and tidy['safety_buffer'] == 86400, 'auto-tidy schedule')
        authority = url + '/issuer/' + status('pkiissuer', 'demo-intermediate')['id']
        return [authority + '/der', authority + '/crl/der', url + '/ocsp']

    def check_cel(self, root, intermediate):
        path = MOUNT + 'cel/issue/workload'
        leaf = self.request(path, {'common_name': HOST, 'ttl': '10m'})
        verify_leaf(leaf, HOST, root, intermediate, ttl=600)
        for host, ttl in [('outside.example.test', '10m'), (HOST, '16m')]:
            code, result = self.bao.request(self.tenant, 'POST', path, {'common_name': host, 'ttl': ttl}, self.token)
            # OpenBao 2.7 surfaces a CEL denial string as a backend error. Require our exact policy reason.
            require(code in (400, 500) and any('workload identity or lifetime denied' in msg
                    for msg in result.get('errors', [])), 'CEL denial reason')

    def key_transfer(self):
        for obj in examples('key-transfer'):
            install(obj)
        certificates = {}
        public_keys = []
        ids = []
        for mount in ('transfer-exported', 'transfer-import'):
            issuer = self.request(f'{mount}/issuer/{mount}')
            certificates[mount] = issuer['certificate']
            key_id = status('pkikey', mount)['id']
            require(issuer['key_id'] == key_id, 'issuer did not use transferred key')
            ids.append(key_id)
            public_keys.append(subprocess.check_output(
                ['openssl', 'x509', '-noout', '-pubkey'], input=issuer['certificate'].encode()))
        require(ids[0] != ids[1] and public_keys[0] == public_keys[1], 'key transfer between mounts')
        signing = self.request('transfer-leaves/issuer/transfer-issuer')
        path = 'transfer-leaves/issue/subnet'
        leaf = self.request(path, {'common_name': HOST, 'ip_sans': ['192.0.2.42']})
        verify_leaf(leaf, HOST, certificates['transfer-import'], signing['certificate'], ip='192.0.2.42')
        code, result = self.bao.request(self.tenant, 'POST', path,
                                        {'common_name': HOST, 'ip_sans': ['198.51.100.1']}, self.token)
        require(code == 400 and any('198.51.100.1' in msg and 'not allowed in this role' in msg
                                    for msg in result.get('errors', [])), 'IP SAN outside allowed subnet')
        print('PASS: exported and reimported keys have distinct OpenBao IDs and matching public keys')

    def check_csr(self, root, intermediate):
        with tempfile.TemporaryDirectory(prefix='obco-csr-') as tmp:
            csr = subprocess.check_output([
                'openssl', 'req', '-new', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                '-nodes', '-keyout', str(Path(tmp) / 'key.pem'), '-subj', f'/CN={HOST}',
                '-addext', f'subjectAltName=DNS:{HOST},DNS:second.apps.example.test'
            ], text=True, stderr=subprocess.PIPE)
            signed = self.request(MOUNT + 'sign/server', {'csr': csr, 'ttl': '10m'})
            verify_leaf(signed, 'second.apps.example.test', root, intermediate, ttl=600)
            public = subprocess.check_output(['openssl', 'req', '-pubkey', '-noout'], input=csr.encode())
            issued = subprocess.check_output(['openssl', 'x509', '-pubkey', '-noout'],
                                             input=signed['certificate'].encode())
            require(public == issued and 'private_key' not in signed, 'CSR public key binding')

    def advanced(self):
        objects = examples('advanced')
        for obj in objects:
            install(obj)
        root, intermediate = self.check_ca()
        urls = self.check_config()
        role = next(obj for obj in objects if obj['kind'] == 'PKIRole')
        path = MOUNT + 'issue/server'
        leaf = self.request(path, {'common_name': HOST})
        verify_leaf(leaf, HOST, root, intermediate, ttl=1800, urls=urls)
        try:
            install({**role, 'spec': {**role['spec'], 'ttl': '10m'}})
            renewed = self.request(path, {'common_name': HOST})
            verify_leaf(renewed, HOST, root, intermediate, ttl=600)
        finally:
            install(role)
        for invalid in [{'common_name': 'apps.example.test'}, {'common_name': '*.apps.example.test'},
                        {'common_name': HOST, 'ip_sans': ['192.0.2.1']}]:
            self.request(path, invalid, 400)
        self.request(path, {'common_name': HOST, 'uri_sans': 'spiffe://outside.test/wrong'}, 400)
        self.check_csr(root, intermediate)
        self.check_cel(root, intermediate)
        self.role_lifecycle(role)
        require(self.check_ca() == (root, intermediate), 'role adoption changed the CA chain')
        print(f'PASS: {self.tenant} PKI chain, key and issuer IDs, config, constrained issuance, CEL and Orphan')
        return root, intermediate


def test_examples():
    with identity.forward('openbao', 'openbao-active', 8200) as port:
        bao = identity.Bao(port)
        token = identity.read_secret('openbao-e2e', 'openbao')['token']
        lab.select_tenant('root')
        lab.PREFIX = ''
        root = Scenario(bao, token, 'root')
        root.simple()
        root.fixed_dates()
        root.key_transfer()
        chains = [root.advanced()]
        for tenant, namespace in lab.TENANTS.items():
            if namespace:
                lab.select_tenant(tenant)
                chains.append(Scenario(bao, token, namespace.removeprefix('lab-')).advanced())
        require(all(len(set(tier)) == len(chains) for tier in zip(*chains)), 'tenants share CA material')
