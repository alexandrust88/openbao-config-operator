"""CI-only PKI interoperability probes against the disposable kind OpenBao."""
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

import identity
import pki as lab

NAMESPACE = 'obco-lab-pki-root'
# renovate: datasource=docker depName=goacme/lego
LEGO_IMAGE = 'goacme/lego:v5.10.3@sha256:0fa29493509862be957ae838f71b1694dc62f57bd39deedad339b9d62d43bbf3'
# renovate: datasource=docker depName=smallstep/step-ca
STEP_IMAGE = 'smallstep/step-ca:0.31.0@sha256:6ff9152b060fda4002b866be24f483d2ec306e73ddcf5be7a6b0dea0c4da296a'


def run(*args, cwd=None):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if result.returncode:
        raise RuntimeError('PKI client failed: ' + args[0] + ' ' + args[1])
    return result.stdout


class API:
    def __init__(self, port):
        self.base = 'https://localhost:' + str(port) + '/v1/'
        ca = json.loads(lab.kubectl('-n', 'openbao', 'get', 'configmap', 'openbao-ca', '-o', 'json'))['data']['ca.crt']
        self.tls = ssl.create_default_context(cadata=ca)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), identity.NoBaoRedirect(),
                                                  urllib.request.HTTPSHandler(context=self.tls))
        self.token = identity.read_secret('openbao-e2e', 'openbao')['token']

    def raw(self, path, data=None, content_type='application/json', *, namespace=''):
        headers = {'X-Vault-Token': self.token, 'Content-Type': content_type}
        if namespace:
            headers['X-Vault-Namespace'] = namespace
        request = urllib.request.Request(self.base + path, headers=headers, data=data)
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            error.close()
            raise RuntimeError(f'OpenBao PKI request failed with HTTP {error.code}; response withheld') from None

    def require_acme_nonce(self, mount):
        request = urllib.request.Request(self.base + mount + '/acme/new-nonce', method='HEAD')
        try:
            with self.opener.open(request, timeout=30) as response:
                if not response.headers.get('Replay-Nonce'):
                    raise RuntimeError('ACME Replay-Nonce header missing; check SecretsMount.allowedResponseHeaders')
        except urllib.error.HTTPError as error:
            error.close()
            raise RuntimeError(f'ACME nonce probe failed with HTTP {error.code}; response withheld') from None

    def call(self, path, payload=None):
        body = self.raw(path, json.dumps(payload).encode() if payload is not None else None)
        return json.loads(body).get('data', {}) if body else {}


def issue(api, mount, domain='localhost'):
    return api.call(mount + '/issue/client', {'common_name': domain, 'ttl': '1h'})


def mount(name, response_headers=None):
    spec = {'path': name, 'type': 'pki', 'maxLeaseTTL': '8760h'}
    if response_headers:
        spec['allowedResponseHeaders'] = response_headers
    lab.resource('sys', 'SecretsMount', name, spec)
    lab.wait_ready('secretsmount', name)


def role(name, domain='localhost', issuer_name=None):
    spec = {'mountPath': name, 'name': 'client',
                 'allowedDomains': [domain], 'allowBareDomains': True, 'allowLocalhost': True,
                 'maxTTL': '1h', 'keyType': 'ec', 'keyBits': 256}
    if issuer_name is not None:
        spec['issuer'] = {'issuerName': issuer_name}
    lab.resource('secrets', 'PKIRole', name + '-client', spec)
    lab.wait_ready('pkirole', name + '-client')


def root_issuer(name, common_name):
    lab.resource('secrets', 'PKIIssuer', name, {'mountPath': name, 'name': 'root', 'type': 'root',
                 'key': {'source': 'internal', 'type': 'ec', 'bits': 256},
                 'certificate': {'commonName': common_name, 'ttl': '24h'}})
    lab.wait_ready('pkiissuer', name)


def client_check(certificate, bundle, succeeds=True):
    with tempfile.TemporaryDirectory(prefix='obco-tls-client-') as directory:
        directory = Path(directory)
        (directory / 'cert').write_text(certificate['certificate'] + '\n' + '\n'.join(certificate.get('ca_chain', [])))
        (directory / 'key').write_text(certificate['private_key'])
        (directory / 'key').chmod(0o600)
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(directory / 'cert', directory / 'key')
        client_context = ssl.create_default_context(cadata=bundle)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(10)
            def serve():
                connection, _ = listener.accept()
                try:
                    with server_context.wrap_socket(connection, server_side=True) as tls:
                        tls.sendall(b'PKI OK')
                except ssl.SSLError:
                    connection.close()
            thread = threading.Thread(target=serve)
            thread.start()
            try:
                try:
                    with socket.create_connection(listener.getsockname(), timeout=10) as connection:
                        with client_context.wrap_socket(connection, server_hostname='localhost') as tls:
                            accepted = tls.recv(16) == b'PKI OK'
                except ssl.SSLCertVerificationError:
                    accepted = False
                if accepted != succeeds:
                    raise RuntimeError('TLS client trust result differed from expected rotation phase')
            finally:
                thread.join(timeout=12)


def bundle(certs):
    lab.apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'pki-roots', 'namespace': 'cert-manager'},
               'data': {'roots.pem': '\n'.join(certs)}})
    lab.apply({'apiVersion': 'trust.cert-manager.io/v1alpha1', 'kind': 'Bundle',
               'metadata': {'name': 'pki-trust'}, 'spec': {'sources': [{'configMap': {'name': 'pki-roots', 'key': 'roots.pem'}}],
               'target': {'configMap': {'key': 'roots.pem'}, 'namespaceSelector': {'matchLabels': {'lab.obco.dev/trust': 'pki'}}}}})
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        value = lab.kubectl('-n', NAMESPACE, 'get', 'configmap', 'pki-trust', '--ignore-not-found', '-o', 'json')
        if value.strip():
            pem = json.loads(value).get('data', {}).get('roots.pem', '')
            if all(cert.strip() in pem for cert in certs) and pem.count('BEGIN CERTIFICATE') == len(certs):
                return pem
        time.sleep(2)
    raise RuntimeError('trust-manager did not propagate the requested CA set')


def trust_rotation(api):
    certificates = []
    roots = []
    lab.kubectl('label', 'namespace', NAMESPACE, 'lab.obco.dev/trust=pki', '--overwrite')
    for generation in ('old', 'new'):
        name = 'pki-rotation-' + generation
        mount(name)
        lab.resource('secrets', 'PKIIssuer', name, {'mountPath': name, 'name': generation, 'type': 'root',
                     'key': {'source': 'internal', 'type': 'ec', 'bits': 256},
                     'certificate': {'commonName': 'Lab rotation ' + generation, 'ttl': '24h'}})
        lab.wait_ready('pkiissuer', name)
        roots.append(api.raw(name + '/ca/pem').decode())
        role(name)
        certificates.append(issue(api, name))
    old = bundle(roots[:1])
    client_check(certificates[0], old)
    client_check(certificates[1], old, False)
    overlap = bundle(roots)
    for certificate in certificates:
        client_check(certificate, overlap)
    new = bundle(roots[1:])
    client_check(certificates[1], new)
    client_check(certificates[0], new, False)
    print('PASS: trust-manager propagation, TLS handshakes, overlapping CA rotation and old-CA rejection')


def job(name, image, script, files, ports=None):
    secret_name = name + '-input'
    identity.apply([identity.secret(secret_name, NAMESPACE, files)])
    lab.kubectl('-n', NAMESPACE, 'delete', 'job', name, '--ignore-not-found', '--wait=true')
    lab.apply({'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'name': name, 'namespace': NAMESPACE},
               'spec': {'backoffLimit': 0, 'activeDeadlineSeconds': 240, 'template': {'metadata': {'labels': {'pki-probe': name}},
               'spec': {'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                        'securityContext': {'runAsUser': 1000, 'runAsGroup': 1000, 'fsGroup': 1000},
                        'containers': [{'name': 'probe', 'image': image, 'command': ['/bin/sh', '-ec', script],
                         'ports': ports or [], 'env': [{'name': 'HOME', 'value': '/work'}],
                         'securityContext': {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                         'volumeMounts': [{'name': 'input', 'mountPath': '/input', 'readOnly': True}, {'name': 'work', 'mountPath': '/work'}]}],
                        'volumes': [{'name': 'input', 'secret': {'secretName': secret_name}}, {'name': 'work', 'emptyDir': {}}]}}}})
    try:
        deadline = time.monotonic() + 260
        while time.monotonic() < deadline:
            current = json.loads(lab.kubectl('-n', NAMESPACE, 'get', 'job', name, '-o', 'json'))
            conditions = current.get('status', {}).get('conditions', [])
            if any(c['type'] == 'Failed' and c['status'] == 'True' for c in conditions):
                pods = json.loads(lab.kubectl('-n', NAMESPACE, 'get', 'pods', '-l', 'job-name=' + name, '-o', 'json'))
                exit_codes = []
                for pod in pods.get('items', []):
                    for container in pod.get('status', {}).get('containerStatuses', []):
                        code = container.get('state', {}).get('terminated', {}).get('exitCode')
                        if isinstance(code, int):
                            exit_codes.append(code)
                if name == 'pki-acme' and len(exit_codes) == 1:
                    phase = {40: 'client setup', 41: 'account registration', 42: 'certificate issuance'}.get(exit_codes[0])
                    if phase:
                        raise RuntimeError('ACME probe failed during ' + phase)
                raise RuntimeError('PKI probe Job failed: ' + name + '; container exit codes: ' + str(exit_codes))
            if any(c['type'] == 'Complete' and c['status'] == 'True' for c in conditions):
                break
            time.sleep(2)
        else:
            raise RuntimeError('PKI probe Job timed out: ' + name)
        return lab.kubectl('-n', NAMESPACE, 'logs', 'job/' + name).decode()
    finally:
        lab.kubectl('-n', NAMESPACE, 'delete', 'job', name, '--ignore-not-found', '--wait=false')
        lab.kubectl('-n', NAMESPACE, 'delete', 'secret', secret_name, '--ignore-not-found')


def acme(api):
    name = 'pki-acme'
    domain = 'acme.' + NAMESPACE + '.svc.cluster.local'
    mount(name, ['Last-Modified', 'Replay-Nonce', 'Link', 'Location'])
    root_issuer(name, 'Lab ACME root')
    role(name, domain)
    address = 'https://openbao-active.openbao.svc:8200/v1/' + name
    lab.resource('secrets', 'PKIConfig', name, {'mountPath': name, 'cluster': {'path': address, 'aiaPath': address}})
    lab.wait_ready('pkiconfig', name)
    lab.resource('secrets', 'PKIACMEConfig', name, {'mountPath': name, 'enabled': True,
                 'allowedRoles': ['client'], 'defaultDirectoryPolicy': 'role:client'})
    lab.wait_ready('pkiacmeconfig', name)
    api.require_acme_nonce(name)
    lab.apply({'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'acme', 'namespace': NAMESPACE},
               'spec': {'selector': {'pki-probe': 'pki-acme'}, 'ports': [{'port': 80, 'targetPort': 8080}]}})
    ca = json.loads(lab.kubectl('-n', 'openbao', 'get', 'configmap', 'openbao-ca', '-o', 'json'))['data']['ca.crt']
    script = ('export LEGO_CA_CERTIFICATES=/input/bao-ca.pem\n'
              '/lego run --path=/work/lego --server=' + address + '/acme/directory --accept-tos '
              '--email=ci@example.invalid --domains=' + domain + ' --key-type=EC256 --enable-cn '
              '--http --http.address=:8080 >/work/output 2>&1 || { '
              'grep -qi "registration:" /work/output && exit 41; '
              'grep -qi "obtain certificate:" /work/output && exit 42; exit 40; }\n'
              'cat /work/lego/certificates/' + domain + '.crt')
    certificate = job('pki-acme', LEGO_IMAGE, script, {'bao-ca.pem': ca}, [{'containerPort': 8080}])
    with tempfile.TemporaryDirectory(prefix='obco-acme-') as directory:
        Path(directory, 'root').write_bytes(api.raw(name + '/ca/pem'))
        Path(directory, 'leaf').write_text(certificate)
        run('openssl', 'verify', '-CAfile', directory + '/root', '-no-CApath', '-verify_hostname', domain, directory + '/leaf')
    print('PASS: lego ACME account, HTTP-01 validation, issuance and independent chain verification against OpenBao')


def revocation(api):
    name = 'pki-revocation'
    mount(name)
    root_issuer(name, 'Lab revocation root')
    lab.resource('secrets', 'PKIConfig', name, {'mountPath': name,
                 'crl': {'disable': False, 'ocspDisable': False, 'autoRebuild': False}})
    lab.wait_ready('pkiconfig', name)
    role(name)
    certificate = issue(api, name)
    with tempfile.TemporaryDirectory(prefix='obco-revocation-') as directory:
        directory = Path(directory)
        (directory / 'root').write_bytes(api.raw(name + '/ca/pem'))
        (directory / 'leaf').write_text(certificate['certificate'])
        run('openssl', 'ocsp', '-issuer', str(directory / 'root'), '-cert', str(directory / 'leaf'),
            '-no_nonce', '-reqout', str(directory / 'request'))
        api.call(name + '/crl/rotate')
        (directory / 'crl').write_bytes(api.raw(name + '/crl/pem'))
        run('openssl', 'verify', '-CAfile', str(directory / 'root'), '-CRLfile', str(directory / 'crl'),
            '-crl_check', str(directory / 'leaf'))
        for revoked in (False, True):
            if revoked:
                api.call(name + '/revoke', {'serial_number': certificate['serial_number']})
                api.call(name + '/crl/rotate')
            (directory / 'response').write_bytes(api.raw(name + '/ocsp', (directory / 'request').read_bytes(), 'application/ocsp-request'))
            status = run('openssl', 'ocsp', '-respin', str(directory / 'response'), '-issuer', str(directory / 'root'),
                         '-cert', str(directory / 'leaf'), '-CAfile', str(directory / 'root'), '-no_nonce').decode()
            if (': revoked' if revoked else ': good') not in status:
                raise RuntimeError('OCSP did not return the expected signed certificate status')
        (directory / 'crl').write_bytes(api.raw(name + '/crl/pem'))
        result = subprocess.run(['openssl', 'verify', '-CAfile', str(directory / 'root'), '-CRLfile', str(directory / 'crl'),
                                 '-crl_check', str(directory / 'leaf')], capture_output=True, text=True)
        if result.returncode == 0 or 'certificate revoked' not in result.stderr:
            raise RuntimeError('CRL verification did not reject the revoked certificate')
    print('PASS: OpenSSL verifies signed OCSP good/revoked responses and CRL rejection')


def step_intermediate(api):
    name = 'pki-step'
    mount(name)
    generated = api.call(name + '/intermediate/generate/internal', {'common_name': 'bao-intermediate.localhost', 'key_type': 'ec', 'key_bits': 256})
    key_id = generated.get('key_id')
    if not key_id:
        raise RuntimeError('Generated step intermediate has no key identity')
    script = ('step certificate create "Independent step root" /work/root.crt /work/root.key '
              '--profile root-ca --no-password --insecure >/work/output 2>&1\n'
              'step certificate sign /input/issuer.csr /work/root.crt /work/root.key --profile intermediate-ca '
              '--not-after 24h >/work/intermediate.crt 2>>/work/output\n'
              'cat /work/intermediate.crt /work/root.crt')
    chain = job('pki-step', STEP_IMAGE, script, {'issuer.csr': generated['csr']})
    imported = api.call(name + '/intermediate/set-signed', {'certificate': chain})
    issuers = [issuer for issuer, key in imported.get('mapping', {}).items() if key == key_id]
    if len(issuers) != 1:
        raise RuntimeError('Imported step intermediate must have exactly one issuer matching its generated key')
    role(name, issuer_name=issuers[0])
    certificate = issue(api, name)
    with tempfile.TemporaryDirectory(prefix='obco-step-') as directory:
        Path(directory, 'chain').write_text(chain)
        Path(directory, 'leaf').write_text(certificate['certificate'])
        root = chain[chain.rfind('-----BEGIN CERTIFICATE-----'):]
        Path(directory, 'root').write_text(root)
        run('openssl', 'verify', '-CAfile', directory + '/root', '-untrusted', directory + '/chain',
            '-no-CApath', '-verify_hostname', 'localhost', directory + '/leaf')
    client_check(certificate, root)
    print('PASS: upstream step container signs Bao internal-key intermediate; imported chain issues valid TLS certificates')


def check_tenant_crls(chains, retired, crls):
    with tempfile.TemporaryDirectory(prefix='obco-tenant-crl-') as tmp:
        directory = Path(tmp)
        for tenant, (ca, bundle) in chains.items():
            leaf, end, chain = bundle.partition(b'-----END CERTIFICATE-----')
            (directory / 'ca').write_bytes(ca)
            (directory / 'chain').write_bytes(chain)
            (directory / 'current').write_bytes(leaf + end + b'\n')
            (directory / 'retired').write_bytes(retired[tenant])
            verify = ('openssl', 'verify', '-no-CApath', '-CAfile', 'ca', '-untrusted', 'chain',
                      '-crl_check', '-CRLfile', 'crl')
            for issuer in lab.TENANTS:
                (directory / 'crl').write_bytes(crls[issuer])
                result = subprocess.run([*verify, 'current'], cwd=tmp, capture_output=True, timeout=30)
                if (result.returncode == 0) != (tenant == issuer):
                    raise RuntimeError(f'Unexpected CRL trust for {tenant} leaf against {issuer} CRL')
            (directory / 'crl').write_bytes(crls[tenant])
            result = subprocess.run([*verify, 'retired'], cwd=tmp, capture_output=True, timeout=30)
            if result.returncode == 0 or b'certificate revoked' not in result.stderr:
                raise RuntimeError(f'{tenant} CRL did not reject the retired cert-manager leaf as revoked')


def revoke_retired_leaves(api, chains, retired):
    if set(chains) != set(lab.TENANTS) or set(retired) != set(lab.TENANTS):
        raise RuntimeError('Incomplete cert-manager revocation matrix')
    crls = {}
    for tenant, namespace in lab.TENANTS.items():
        certificate = retired[tenant]
        serial = subprocess.run(['openssl', 'x509', '-noout', '-serial'], input=certificate,
                                check=True, capture_output=True, timeout=30).stdout.decode().strip()
        payload = {'serial_number': bytes.fromhex(serial.removeprefix('serial=')).hex(':')}
        api.raw('pki-intermediate/revoke', json.dumps(payload).encode(), namespace=namespace)
        api.raw('pki-intermediate/crl/rotate', namespace=namespace)
        crls[tenant] = api.raw('pki-intermediate/crl/pem', namespace=namespace)
    check_tenant_crls(chains, retired, crls)
    print('PASS: each tenant CRL rejects the retired cert-manager leaf and accepts its replacement')


def test_protocols(chains, retired):
    lab.select_tenant('root')
    with identity.forward('openbao', 'openbao-active', 8200) as port:
        api = API(port)
        revoke_retired_leaves(api, chains, retired)
        trust_rotation(api)
        acme(api)
        revocation(api)
        step_intermediate(api)
