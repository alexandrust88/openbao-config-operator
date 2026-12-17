"""Issue a CSR in each tenant and verify that no other tenant's CA authenticates it."""
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import tempfile

import identity

TENANTS = ('root', 'alpha', 'beta')
EXAMPLES = identity.ROOT / 'examples/kind/combined/pki'
_authorities = {}


def setup():
    _authorities.clear()
    yq = os.environ.get('YQ') or str(identity.ROOT / 'bin/yq')
    paths = [EXAMPLES / (tenant + '.yaml') for tenant in TENANTS]
    objects = json.loads(subprocess.check_output([yq, 'ea', '-o=json', '-I=0', '[.]', *paths]))
    for obj in objects:
        obj['metadata']['namespace'] = identity.NAMESPACE
        obj['spec']['connectionRef']['name'] = identity.CONNECTION
    for kind in ('SecretsMount', 'PKIIssuer', 'PKIRole'):
        group = [obj for obj in objects if obj['kind'] == kind]
        if len(group) != len(TENANTS) * (2 if kind == 'PKIRole' else 1):
            raise RuntimeError(f'incomplete combined PKI manifests for {kind}')
        identity.apply(group)
        identity.wait_ready(group)


def _host(tenant):
    return f'api.{tenant}.example.test'


def _trusted(leaf, host, authority):
    with tempfile.TemporaryDirectory() as tmp:
        ca = Path(tmp) / 'ca.pem'
        ca.write_text(authority)
        result = subprocess.run(['openssl', 'verify', '-no-CApath', '-CAfile', ca,
                                 '-purpose', 'sslserver', '-verify_hostname', host],
                                input=leaf, capture_output=True, text=True)
        return result.returncode == 0


def issue(bao, tenant, token):
    def request(method, path, expected, payload=None):
        code, result = bao.request(tenant, method, 'team-pki/' + path, payload, token)
        if code != expected:
            raise RuntimeError(f'{tenant} {method} team-pki/{path}: HTTP {code}, expected {expected}')
        return result.get('data') or {}

    request('GET', 'config/issuers', 403)
    authority = request('GET', 'issuer/team-ca', 200)['certificate']
    code, response = bao.request(tenant, 'GET', 'auth/token/lookup-self', None, token)
    if code != 200 or not response.get('data', {}).get('entity_id'):
        raise RuntimeError(f'{tenant} caller has no associated entity')
    entity = response['data']['entity_id']
    # OpenBao appends a case-sensitive base62 namespace ID to child entity UUIDs.
    entity_id = r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
    if tenant != 'root':
        entity_id += r'\.[A-Za-z0-9]{6}'
    if not re.fullmatch(entity_id, entity):
        raise RuntimeError(f'{tenant} entity ID has an unexpected format')
    with tempfile.TemporaryDirectory() as tmp:
        def sign(role, host, expected):
            csr = subprocess.check_output([
                'openssl', 'req', '-new', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                '-nodes', '-keyout', str(Path(tmp) / 'key.pem'), '-subj', f'/CN={host}',
                '-addext', f'subjectAltName=DNS:{host}'
            ], stderr=subprocess.PIPE, text=True)
            signed = request('POST', 'sign/' + role, expected, {'csr': csr})
            if expected != 200:
                return None
            leaf = signed['certificate']
            if ('private_key' in signed or not _trusted(leaf, host, authority) or
                    ssl.PEM_cert_to_DER_cert(signed['issuing_ca']) != ssl.PEM_cert_to_DER_cert(authority)):
                raise RuntimeError(f'{tenant} received an invalid PKI response')
            requested = subprocess.check_output(['openssl', 'req', '-pubkey', '-noout'], input=csr.encode())
            issued = subprocess.check_output(['openssl', 'x509', '-pubkey', '-noout'], input=leaf.encode())
            if issued != requested:
                raise RuntimeError(f'{tenant} certificate does not match the submitted CSR')
            return leaf

        leaf = sign('workload', _host(tenant), 200)
        sign('workload', _host('alpha' if tenant != 'alpha' else 'beta'), 400)
        sign('entity', f'{entity}.{tenant}.example.test', 200)
        other = ('1' if entity.startswith('0') else '0') + entity[1:]
        sign('entity', f'{other}.{tenant}.example.test', 400)
    _authorities[tenant] = authority
    return leaf


def verify_isolation(certs):
    if set(certs) != set(TENANTS) or set(_authorities) != set(TENANTS):
        raise RuntimeError('missing tenant certificate or authority')
    for tenant, leaf in certs.items():
        for owner, authority in _authorities.items():
            if _trusted(leaf, _host(tenant), authority) != (tenant == owner):
                raise RuntimeError(f'{tenant} leaf failed isolation check against {owner} CA')
