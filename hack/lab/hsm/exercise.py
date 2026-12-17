#!/usr/bin/env python3
"""Shared black-box external-key consumer checks against a configured PKCS#11 provider."""
import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import hashlib
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab

STAGE = 'provider setup'


class HarnessError(RuntimeError):
    """A locally generated diagnostic containing no provider response or credentials."""


# Never forward raw plugin diagnostics, which may contain key material or credentials.
PROVIDER_REASON = re.compile(
    r'\b(?:CKR_(?:DEVICE_ERROR|DEVICE_REMOVED|FUNCTION_FAILED|GENERAL_ERROR|KEY_FUNCTION_NOT_PERMITTED|'
    r'KEY_HANDLE_INVALID|MECHANISM_INVALID|MECHANISM_PARAM_INVALID|PIN_INCORRECT|TOKEN_NOT_PRESENT|'
    r'USER_NOT_LOGGED_IN)|Private key not found|Public key not found|Secret key not found|object not found|'
    r'no objects found|no matching token|private key has no CKA_ID)\b'
)


def provider_reason(text):
    return ', '.join(sorted(set(PROVIDER_REASON.findall(text))))


def check_response(status, result, method, path, expected, error_contains=None):
    if not isinstance(result, dict):
        raise HarnessError(f'{method} {path}: malformed HTTP {status} response')
    messages = result.get('errors', [])
    if not isinstance(messages, list) or not all(isinstance(m, str) for m in messages):
        raise HarnessError(f'{method} {path}: malformed HTTP {status} error response')
    if status not in expected:
        reason = provider_reason('\n'.join(messages))
        suffix = f' ({reason})' if reason else ''
        raise HarnessError(f'{method} {path}: unexpected HTTP {status}{suffix}')
    data = result.get('data')
    if status < 400 and (messages or (data is not None and not isinstance(data, dict))):
        raise HarnessError(f'{method} {path}: inconsistent HTTP {status} success response')
    if status >= 400 and data:
        raise HarnessError(f'{method} {path}: HTTP {status} returned unexpected data')
    if error_contains and (len(messages) != 1 or error_contains not in messages[0]):
        raise HarnessError('negative operation failed without the expected API error')
    if status == 500 and expected == (404, 500):
        kind, reference = path.rsplit('/', 2)[-2:]
        missing = f'unable to find PKI {kind} for reference: {reference}'
        # OpenBao wraps routed backend errors with go-multierror before JSON encoding.
        accepted = (missing, '1 error occurred:\n\t* ' + missing)
        if kind not in ('key', 'issuer') or len(messages) != 1 or messages[0].strip() not in accepted:
            raise HarnessError(f'{method} {path}: HTTP 500 without the expected absent-reference error')
    return data or {}


def check_outage(call, tenant, mount, status, result):
    # The server request deadline can expire before the remote PKCS#11 library returns.
    errors = result.get('errors') or []
    markers = ('CKR_DEVICE_ERROR', 'CKR_DEVICE_REMOVED', 'CKR_FUNCTION_FAILED', 'CKR_GENERAL_ERROR',
               'CKR_TOKEN_NOT_PRESENT', 'context deadline exceeded', 'code = DeadlineExceeded')
    messages = [e for e in errors if isinstance(e, str)] if isinstance(errors, list) else []
    if (status not in (400, 500, 503) or result.get('data') or len(messages) != 1 or len(errors) != 1
            or not any(marker in messages[0] for marker in markers)):
        categories = ('context canceled', 'connection refused', 'unavailable', 'permission denied',
                      'internal error', 'missing grant', 'key not found', 'pkcs11')
        category = next((name for name in categories if any(name in e.lower() for e in messages)), 'unknown')
        raise HarnessError(f'provider outage: HTTP {status}, errors={len(messages)}, '
                           f'data={bool(result.get("data"))}, category={category}')
    control = call(tenant, 'POST', mount + '/sign/outage-control', {'input': base64.b64encode(b'outage probe').decode()})
    if not control.get('signature'):
        raise HarnessError('local Transit signing unavailable during provider outage')


def managed(profile, tenant, kind, name, spec, policy='Delete'):
    common = {'connectionRef': {'name': lab.CONNECTION}, 'deletionPolicy': policy}
    if tenant != 'root':
        common['openbaoNamespace'] = 'lab-' + tenant
    result = lab.obj(kind, f'{profile}-{tenant}-{name}', api='secrets.obco.dev/v1alpha1', spec={**common, **spec})
    if policy == 'Delete':
        result['metadata']['annotations'] = {'obco.dev/allow-destructive-delete': 'true'}
    return result


def delete(obj):
    lab.kube('-n', lab.NAMESPACE, 'delete', obj['kind'] + '.secrets.obco.dev', obj['metadata']['name'], '--wait=true', '--timeout=180s')


def assert_not_ready(obj, reference):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        current = json.loads(lab.kube('-n', lab.NAMESPACE, 'get', obj['kind'] + '.secrets.obco.dev', obj['metadata']['name'], '-o', 'json'))
        for condition in current.get('status', {}).get('conditions', []):
            if condition['type'] == 'Ready' and condition['status'] == 'False' and condition.get('observedGeneration') == current['metadata']['generation']:
                message = condition.get('message', '').lower()
                if f'key "{reference}" does not exist' not in message:
                    raise HarnessError('negative CR failed for an unrelated reason')
                return
        time.sleep(2)
    raise HarnessError('invalid external reference did not become NotReady')


def subject_key_id(public_der):
    def element(offset, expected):
        if offset + 2 > len(public_der) or public_der[offset] != expected:
            raise HarnessError('invalid provider SubjectPublicKeyInfo')
        length = public_der[offset + 1]
        start = offset + 2
        if length & 128:
            count = length & 127
            if count == 0 or start + count > len(public_der):
                raise HarnessError('invalid provider SubjectPublicKeyInfo length')
            length = int.from_bytes(public_der[start:start + count], 'big')
            start += count
        end = start + length
        if end > len(public_der):
            raise HarnessError('truncated provider SubjectPublicKeyInfo')
        return start, end

    sequence, sequence_end = element(0, 48)
    if sequence_end != len(public_der):
        raise HarnessError('provider SubjectPublicKeyInfo has trailing data')
    _, algorithm_end = element(sequence, 48)
    bits, end = element(algorithm_end, 3)
    if end != sequence_end or bits >= end or public_der[bits] != 0:
        raise HarnessError('provider public key has unused bits')
    return hashlib.sha1(public_der[bits + 1:end], usedforsecurity=False).hexdigest()


def run(profile, config, provider_public, restart, provider_check, mappings=None, signing_options=None, outage=None, failover=None):
    global STAGE
    pki_signing = {'usePSS': True, 'signatureBits': 256} if (signing_options or {}).get('signature_algorithm') == 'pss' else {}
    mappings = mappings or {'aes': {'label': 'hsm-aes'}, 'signing': {'label': 'hsm-signing'}}
    token = lab.read_secret('openbao-e2e', 'openbao')['token']
    mount, pki = profile + '-transit', profile + '-pki'
    child = lab.cr('BaoNamespace', 'lab-alpha', {'name': 'lab-alpha'})
    lab.apply([child]); lab.wait_ready([child])

    def call(tenant, method, path, body=None, expected=(200, 204), error_contains=None):
        with lab.forward('openbao', 'openbao-active', 8200) as port:
            status, result = lab.Bao(port).request(tenant, method, path, body, token)
        return check_response(status, result, method, path, expected, error_contains)

    def crypto(tenant):
        message = b'independent PKCS11 external-key regression'
        encoded = base64.b64encode(message).decode()
        ciphertext = call(tenant, 'POST', mount + '/encrypt/aes', {'plaintext': encoded})['ciphertext']
        if call(tenant, 'POST', mount + '/decrypt/aes', {'ciphertext': ciphertext})['plaintext'] != encoded:
            raise HarnessError('provider-backed encryption round-trip differs')
        signature = call(tenant, 'POST', mount + '/sign/signing', {'input': encoded, 'hash_algorithm': 'sha2-256', **(signing_options or {})})['signature']
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'public.der').write_bytes(provider_public)
            (directory / 'message').write_bytes(message)
            (directory / 'signature').write_bytes(base64.b64decode(signature.split(':')[-1]))
            subprocess.run(['openssl', 'pkey', '-pubin', '-inform', 'DER', '-in', str(directory / 'public.der'), '-out', str(directory / 'public.pem')], check=True, capture_output=True)
            verify_options = ['-sigopt', 'rsa_padding_mode:pss', '-sigopt', 'rsa_pss_saltlen:auto'] if (signing_options or {}).get('signature_algorithm') == 'pss' else []
            subprocess.run(['openssl', 'dgst', '-sha256', '-verify', str(directory / 'public.pem'), '-signature', str(directory / 'signature'), *verify_options, str(directory / 'message')], check=True, capture_output=True)

    for tenant in ('root', 'alpha'):
        STAGE = tenant + ' configuration and initial key readback'
        config_name = profile + '-' + tenant
        print(profile + ': ' + tenant + ' configuring CRs and checking crypto/PKI', flush=True)
        mounts = [lab.cr('SecretsMount', profile + '-' + tenant + '-' + kind, {'path': path, 'type': kind}, tenant) for kind, path in [('transit', mount), ('pki', pki)]]
        lab.apply(mounts); lab.wait_ready(mounts)
        call(tenant, 'POST', 'sys/external-keys/configs/' + config_name, config)
        for key, mapping in mappings.items():
            path = 'sys/external-keys/configs/' + config_name + '/keys/' + key
            call(tenant, 'POST', path, mapping)
            call(tenant, 'POST', path + '/grants/' + mount, {})
            if key == 'signing':
                call(tenant, 'POST', path + '/grants/' + pki, {})
        keys = [managed(profile, tenant, 'TransitKey', key, {'mountPath': mount, 'name': key, 'type': 'external-key', 'externalKeyRef': config_name + ':' + key, 'deletionAllowed': True}) for key in ('aes', 'signing')]
        key = managed(profile, tenant, 'PKIKey', 'key', {'mountPath': pki, 'name': 'provider-key', 'type': 'kms', 'externalKeyRef': config_name + ':signing'})
        issuer = managed(profile, tenant, 'PKIIssuer', 'issuer', {'mountPath': pki, 'name': 'provider-root', 'type': 'root', 'key': {'source': 'kms', 'externalKeyRef': config_name + ':signing'}, 'certificate': {'commonName': 'HSM ' + tenant, 'ttl': '1h', **pki_signing}})
        # OpenBao deduplicates by public key. An issuer created first can claim the key without its name.
        lab.apply(keys + [key])
        lab.wait_ready(keys + [key])
        lab.apply([issuer])
        lab.wait_ready([issuer])
        binding = call(tenant, 'GET', mount + '/keys/aes')
        if binding.get('type') != 'external-key' or binding.get('keys', {}).get('1') != config_name + ':aes':
            raise HarnessError('encryption consumer has the wrong external-key binding')
        observed_key = call(tenant, 'GET', pki + '/key/provider-key')
        if not observed_key.get('key_id') or observed_key.get('subject_key_id', '').replace(':', '').lower() != subject_key_id(provider_public):
            raise HarnessError('PKIKey readback differs from provider public key')
        original_plaintext = base64.b64encode(b'consumer deletion survival').decode()
        original_ciphertext = call(tenant, 'POST', mount + '/encrypt/aes', {'plaintext': original_plaintext})['ciphertext']
        crypto(tenant)
        ca = call(tenant, 'GET', pki + '/issuer/provider-root')['certificate']
        role = managed(profile, tenant, 'PKIRole', 'role', {'mountPath': pki, 'name': 'test', 'issuer': {'issuerRef': {'name': issuer['metadata']['name']}}, 'allowedDomains': ['example.test'], 'allowSubdomains': True, 'maxTTL': '15m', **pki_signing})
        lab.apply([role]); lab.wait_ready([role])
        leaf = call(tenant, 'POST', pki + '/issue/test', {'common_name': 'app.example.test', 'ttl': '5m'})['certificate']
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'ca.pem').write_text(ca); (directory / 'leaf.pem').write_text(leaf)
            public = subprocess.run(['openssl', 'x509', '-in', str(directory / 'ca.pem'), '-pubkey', '-noout'], check=True, capture_output=True).stdout
            der = subprocess.run(['openssl', 'pkey', '-pubin', '-outform', 'DER'], input=public, check=True, capture_output=True).stdout
            if der != provider_public:
                raise HarnessError('CA does not use provider public key')
            subprocess.run(['openssl', 'verify', '-verify_hostname', 'app.example.test', '-CAfile', str(directory / 'ca.pem'), str(directory / 'leaf.pem')], check=True, capture_output=True)
        STAGE = tenant + ' negative references and grants'
        print(profile + ': ' + tenant + ' checking negative cases and lifecycle', flush=True)
        bad = managed(profile, tenant, 'TransitKey', 'missing', {'mountPath': mount, 'name': 'missing', 'type': 'external-key', 'externalKeyRef': config_name + ':missing'}, 'Orphan')
        lab.apply([bad]); assert_not_ready(bad, config_name + ':missing')
        call(tenant, 'GET', mount + '/keys/missing', expected=(404,))
        crypto(tenant)
        delete(bad)
        if tenant == 'alpha':
            root_ref = profile + '-root:aes'
            isolated = managed(profile, tenant, 'TransitKey', 'root-only', {'mountPath': mount, 'name': 'root-only', 'type': 'external-key', 'externalKeyRef': root_ref}, 'Orphan')
            lab.apply([isolated]); assert_not_ready(isolated, root_ref)
            call(tenant, 'GET', mount + '/keys/root-only', expected=(404,))
            delete(isolated)
        denied = mount + '-denied'
        call(tenant, 'POST', 'sys/mounts/' + denied, {'type': 'transit'})
        call(tenant, 'POST', denied + '/keys/denied', {'type': 'external-key', 'external_key_ref': config_name + ':aes'}, expected=(400, 403), error_contains='is missing grant for key')
        orphan = managed(profile, tenant, 'TransitKey', 'orphan', {'mountPath': mount, 'name': 'orphan', 'type': 'external-key', 'externalKeyRef': config_name + ':signing'}, 'Orphan')
        lab.apply([orphan]); lab.wait_ready([orphan]); delete(orphan)
        call(tenant, 'GET', mount + '/keys/orphan')
        if outage:
            STAGE = tenant + ' outage control key'
            call(tenant, 'POST', mount + '/keys/outage-control', {'type': 'ecdsa-p256'})
            STAGE = tenant + ' provider outage'

            def unavailable():
                with lab.forward('openbao', 'openbao-active', 8200) as port:
                    status, result = lab.Bao(port).request(
                        tenant, 'POST', mount + '/sign/signing',
                        {'input': base64.b64encode(b'outage probe').decode(), **(signing_options or {})},
                        token, timeout=150)
                check_outage(call, tenant, mount, status, result)

            outage(unavailable)
            STAGE = tenant + ' crypto after provider recovery'
            crypto(tenant)
        if failover:
            STAGE = tenant + ' raft failover and crypto'
            failover(lambda: crypto(tenant))
        STAGE = tenant + ' restart and crypto'
        restart()
        crypto(tenant)
        STAGE = tenant + ' consumer deletion and provider survival'
        for obj in keys + [role, issuer, key]:
            STAGE = tenant + ' delete ' + obj['kind'] + '/' + obj['metadata']['name']
            delete(obj)
        for path in (mount + '/keys/aes', mount + '/keys/signing'):
            STAGE = tenant + ' verify absent ' + path
            call(tenant, 'GET', path, expected=(404,))
        for path in (pki + '/issuer/provider-root', pki + '/key/provider-key'):
            STAGE = tenant + ' verify absent ' + path
            call(tenant, 'GET', path, expected=(404, 500))
        STAGE = tenant + ' independent provider survival check'
        provider_check()
        STAGE = tenant + ' recreate transit consumers'
        lab.apply(keys); lab.wait_ready(keys)
        STAGE = tenant + ' decrypt ciphertext from deleted consumer'
        if call(tenant, 'POST', mount + '/decrypt/aes', {'ciphertext': original_ciphertext})['plaintext'] != original_plaintext:
            raise HarnessError('recreated consumer cannot decrypt ciphertext from its predecessor')
        crypto(tenant)
        if tenant == 'alpha':
            policy = lab.cr('ACLPolicy', profile + '-root-reader', {'name': profile + '-root-reader', 'policy': 'path \"' + mount + '/keys/aes\" { capabilities = [\"read\"] }'})
            lab.apply([policy]); lab.wait_ready([policy])
            with lab.forward('openbao', 'openbao-active', 8200) as port:
                bao = lab.Bao(port)
                status, response = bao.request('root', 'POST', 'auth/token/create', {'policies': [profile + '-root-reader'], 'no_default_policy': True, 'ttl': '5m'}, token)
                lab.expect(status, 200, 'scoped token creation')
                scoped = response['auth']['client_token']
                try:
                    status, _ = bao.request('root', 'GET', mount + '/keys/aes', token=scoped)
                    lab.expect(status, 200, 'root scoped token positive')
                    status, _ = bao.request('alpha', 'GET', mount + '/keys/aes', token=scoped)
                    lab.expect(status, 403, 'cross-namespace key access denied')
                finally:
                    status, _ = bao.request('root', 'POST', 'auth/token/revoke', {'token': scoped}, token)
                    lab.expect(status, 204, 'scoped test token revocation')
        print(profile + ': ' + tenant + ' crypto, PKI, negative, restart, orphan, deletion and provider survival passed')
