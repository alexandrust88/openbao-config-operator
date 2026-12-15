#!/usr/bin/env python3
"""CI-only PKCS#11 provider installation on the disposable raft lab."""
import base64
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab
import exercise

PKCS11_REASON = re.compile(r'CKR_[A-Z0-9_]+|[A-Za-z/]+ key[a-z ]* not found|object not found')


def patch(kind, name, payload):
    lab.kube('-n', 'openbao', 'patch', kind, name, '--type=merge', '--patch-file=/dev/stdin', data=json.dumps(payload))


def plugin_sha():
    value = os.environ.get('LAB_PKCS11_PLUGIN_SHA', '')
    if not re.fullmatch('[0-9a-f]{64}', value):
        raise exercise.HarnessError('LAB_PKCS11_PLUGIN_SHA must be the sha256 of /plugins/pkcs11 in the built image')
    return value


def plugin_config(alias, library, env, sha256):
    return '\nplugin_directory = "/plugins"\nplugin_auto_register = true\nplugin_auto_download = false\n' + \
        'plugin "kms" "pkcs11" {\n  command = "pkcs11"\n  sha256sum = ' + json.dumps(sha256) + \
        '\n  args = ' + json.dumps(['-alias=' + alias + '=' + library]) + '\n  env = ' + json.dumps(env) + '\n}\n'


def rollout(image, alias, library, env, secret_mount=None):
    config = json.loads(lab.kube('-n', 'openbao', 'get', 'configmap', 'openbao', '-o', 'json'))['data']['server.hcl']
    if 'plugin_directory' in config or 'plugin "kms"' in config:
        raise RuntimeError('HSM CI requires fresh raft profile without existing plugin configuration')
    patch('configmap', 'openbao', {'data': {'server.hcl': config + plugin_config(alias, library, env, plugin_sha())}})
    sts = json.loads(lab.kube('-n', 'openbao', 'get', 'statefulset', 'openbao', '-o', 'json'))
    pod = sts['spec']['template']['spec']
    container = next(c for c in pod['containers'] if c['name'] == 'openbao')
    container['image'] = image
    container['resources']['limits']['memory'] = '512Mi'
    if secret_mount:
        secret, mount = secret_mount
        pod['volumes'].append({'name': 'hsm-client', 'secret': {'secretName': secret}})
        container['volumeMounts'].append({'name': 'hsm-client', 'mountPath': mount, 'readOnly': True})
    patch('statefulset', 'openbao', {'spec': {'template': {'spec': pod}}})
    lab.kube('-n', 'openbao', 'rollout', 'status', 'statefulset/openbao', '--timeout=300s')


def execute(script, data=None):
    return lab.kube('-n', 'openbao', 'exec', '-i', 'openbao-0', '--', 'sh', '-ec', script, data=data)


def pkcs11_step(step, script):
    try:
        return execute(script)
    except lab.KubectlError as error:
        raise exercise.HarnessError('PKCS#11 ' + step + ' failed: ' + pkcs11_reason(error)) from None


def pkcs11_reason(error):
    # Only fixed pkcs11-tool/PKCS#11 tokens leave the pod output; the rest of stderr stays withheld.
    return ', '.join(sorted(set(PKCS11_REASON.findall(error.stderr)))) or 'no PKCS#11 reason reported'


def confirm_outage(prefix, p11):
    try:
        execute(prefix + p11 + '--list-objects >/dev/null')
    except lab.KubectlError as error:
        if re.search(r'\bCKR_(DEVICE_ERROR|DEVICE_REMOVED|FUNCTION_FAILED|GENERAL_ERROR|TOKEN_NOT_PRESENT)\b', error.stderr):
            return
        raise exercise.HarnessError('provider outage probe failed: ' + pkcs11_reason(error)) from None
    raise exercise.HarnessError('PKCS#11 still available during provider outage')


def check_pins(prefix, p11):
    try:
        execute(prefix + 'HSM_PIN=$(openssl rand -hex 16) ' + p11 + '--list-objects >/dev/null')
    except lab.KubectlError as error:
        if 'CKR_PIN_INCORRECT' not in error.stderr:
            raise exercise.HarnessError('incorrect PIN failed without CKR_PIN_INCORRECT: ' + pkcs11_reason(error)) from None
    else:
        raise exercise.HarnessError('provider accepted an incorrect PIN')
    pkcs11_step('login with the provisioned PIN', prefix + p11 + '--list-objects >/dev/null')


def provider_check(prefix, p11):
    # pkcs11-tool ignores --label when it picks the key for sign/verify/encrypt/decrypt; only --id selects it.
    pkcs11_step('ECDSA sign', prefix + 'printf independent-provider-survival | openssl dgst -sha256 -binary > /tmp/hsm-message; ' + p11 + '--sign --mechanism ECDSA --id 02 --input-file /tmp/hsm-message --output-file /tmp/hsm-signature >/dev/null')
    pkcs11_step('ECDSA verify', prefix + p11 + '--verify --mechanism ECDSA --id 02 --input-file /tmp/hsm-message --signature-file /tmp/hsm-signature >/dev/null')
    pkcs11_step('AES-ECB encrypt', prefix + 'printf 0123456789abcdef > /tmp/hsm-plain; ' + p11 + '--encrypt --mechanism AES-ECB --id 01 --input-file /tmp/hsm-plain --output-file /tmp/hsm-cipher >/dev/null')
    pkcs11_step('AES-ECB decrypt', prefix + p11 + '--decrypt --mechanism AES-ECB --id 01 --input-file /tmp/hsm-cipher --output-file /tmp/hsm-decrypted >/dev/null')
    try:
        execute('cmp -s /tmp/hsm-plain /tmp/hsm-decrypted')
    except lab.KubectlError:
        raise exercise.HarnessError('PKCS#11 AES-ECB round-trip returned different plaintext') from None


def stage(profile, text):
    exercise.STAGE = text
    print(profile + ': ' + text, flush=True)


def wait_active(exclude=None):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        pods = json.loads(lab.kube('-n', 'openbao', 'get', 'pods', '-l', 'openbao-active=true', '-o', 'json'))['items']
        for pod in pods:
            if pod['metadata']['name'] == exclude or pod['metadata'].get('deletionTimestamp'):
                continue
            if not any(c['type'] == 'Ready' and c['status'] == 'True' for c in pod.get('status', {}).get('conditions', [])):
                continue
            try:
                leader = json.loads(lab.kube('-n', 'openbao', 'exec', pod['metadata']['name'], '--', 'bao', 'read', '-format=json', 'sys/leader'))
                if leader.get('data', leader).get('is_self'):
                    return pod['metadata']['name']
            except (lab.KubectlError, KeyError, json.JSONDecodeError):
                pass
        time.sleep(2)
    raise RuntimeError('raft active leader did not converge')


def single_node():
    token = lab.read_secret('openbao-e2e', 'openbao')['token']
    for peer in ('openbao-2', 'openbao-1'):
        with lab.forward('openbao', 'openbao-active', 8200) as port:
            status, _ = lab.Bao(port).request('root', 'POST', 'sys/storage/raft/remove-peer', {'server_id': peer}, token)
            lab.expect(status, 204, 'remove raft peer before single-node SoftHSM')
        lab.kube('-n', 'openbao', 'scale', 'statefulset/openbao', '--replicas=' + ('2' if peer.endswith('2') else '1'))
        lab.kube('-n', 'openbao', 'wait', '--for=delete', 'pod/' + peer, '--timeout=120s')
        wait_active()
    lab.kube('-n', 'openbao', 'wait', 'pod/openbao-0', '--for=condition=Ready', '--timeout=120s')


def bouncy_deploy(image):
    labels = {'app': 'hsm-bouncy'}
    lab.apply([
        lab.obj('PersistentVolumeClaim', 'hsm-bouncy', 'openbao', spec={'accessModes': ['ReadWriteOnce'], 'storageClassName': 'standard', 'resources': {'requests': {'storage': '1Gi'}}}),
        lab.obj('Deployment', 'hsm-bouncy', 'openbao', api='apps/v1', spec={'replicas': 1, 'strategy': {'type': 'Recreate'}, 'selector': {'matchLabels': labels}, 'template': {'metadata': {'labels': labels}, 'spec': {
            'securityContext': {'runAsUser': 100, 'runAsGroup': 1000, 'fsGroup': 1000},
            'containers': [{'name': 'hsm', 'image': image, 'ports': [{'name': 'api', 'containerPort': 8080}, {'name': 'pkcs11', 'containerPort': 8765}],
                            'readinessProbe': {'tcpSocket': {'port': 8765}, 'periodSeconds': 2},
                            'resources': {'requests': {'cpu': '100m', 'memory': '128Mi'}, 'limits': {'memory': '512Mi'}},
                            'securityContext': {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                            'volumeMounts': [{'name': 'store', 'mountPath': '/var/BouncyHsm'}]}],
            'volumes': [{'name': 'store', 'persistentVolumeClaim': {'claimName': 'hsm-bouncy'}}]}}}),
        lab.obj('Service', 'hsm-bouncy', 'openbao', spec={'selector': labels, 'ports': [{'name': 'api', 'port': 8080}, {'name': 'pkcs11', 'port': 8765}]})])
    lab.kube('-n', 'openbao', 'rollout', 'status', 'deployment/hsm-bouncy', '--timeout=180s')


def restart_bao():
    lab.kube('-n', 'openbao', 'rollout', 'restart', 'statefulset/openbao')
    lab.kube('-n', 'openbao', 'rollout', 'status', 'statefulset/openbao', '--timeout=300s')
    time.sleep(3)


def main(profile):
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('HSM lab execution is restricted to GitHub Actions')
    if profile not in ('bouncyhsm', 'softhsm'):
        raise ValueError('unsupported HSM profile')
    stage(profile, 'preparing provider and raft topology')
    pin, so_pin = secrets.token_hex(16), secrets.token_hex(16)
    lab.apply([lab.secret('hsm-client', 'openbao', {'pin': pin, 'so-pin': so_pin})])
    library = '/usr/local/lib/bouncy.so' if profile == 'bouncyhsm' else '/usr/local/lib/softhsm/libsofthsm2.so'
    env = ['BOUNCY_HSM_CFG_STRING=Server=hsm-bouncy.openbao.svc; Port=8765;'] if profile == 'bouncyhsm' else ['SOFTHSM2_CONF=/etc/softhsm/softhsm2.conf']
    if profile == 'softhsm':
        single_node()
    else:
        bouncy_deploy(os.environ['LAB_BOUNCY_IMAGE'])
    stage(profile, 'rolling out pinned OpenBao plugin image')
    rollout(os.environ['LAB_HSM_IMAGE'], profile, library, env, ('hsm-client', '/run/hsm'))
    stage(profile, 'initialising PKCS11 token')
    if profile == 'bouncyhsm':
        body = {'IsHwDevice': True, 'IsRemovableDevice': False, 'Description': 'CI operator external keys',
                'Token': {'Label': 'obco-hsm', 'SerialNumber': 'obco-ci', 'SimulateHwRng': False, 'SimulateHwMechanism': False,
                          'SimulateQualifiedArea': False, 'SimulateProtectedAuthPath': False, 'SpeedMode': 'WithoutRestriction', 'UserPin': pin, 'SoPin': so_pin}}
        execute("curl -fsS http://hsm-bouncy:8080/Slot -H 'Content-Type: application/json' --data-binary @- >/dev/null", json.dumps(body))
    else:
        execute('mkdir -p /openbao/data/hsm-tokens; softhsm2-util --init-token --free --label obco-hsm --pin "$(cat /run/hsm/pin)" --so-pin "$(cat /run/hsm/so-pin)" >/dev/null 2>&1')
    prefix = 'export ' + ' '.join("'" + x + "'" for x in env) + '; HSM_PIN=$(cat /run/hsm/pin); export HSM_PIN; '
    p11 = 'pkcs11-tool --module ' + library + ' --token-label obco-hsm --login --pin env:HSM_PIN '
    stage(profile, 'checking invalid and valid PIN in independent sessions')
    check_pins(prefix, p11)
    stage(profile, 'generating persistent provider keys')
    pkcs11_step('AES key generation', prefix + p11 + '--keygen --key-type AES:32 --label hsm-aes --id 01 --sensitive >/dev/null')
    pkcs11_step('EC key pair generation', prefix + p11 + '--keypairgen --key-type EC:prime256v1 --label hsm-signing --id 02 --sensitive >/dev/null')
    public = base64.b64decode(pkcs11_step('public key read', prefix + p11 + '--read-object --type pubkey --id 02 --output-file /tmp/hsm-public.der >/dev/null; base64 -w0 /tmp/hsm-public.der'))

    def restart():
        if profile == 'bouncyhsm':
            lab.kube('-n', 'openbao', 'rollout', 'restart', 'deployment/hsm-bouncy')
            lab.kube('-n', 'openbao', 'rollout', 'status', 'deployment/hsm-bouncy', '--timeout=180s')
        restart_bao()

    def outage(check):
        lab.kube('-n', 'openbao', 'scale', 'deployment/hsm-bouncy', '--replicas=0')
        try:
            lab.kube('-n', 'openbao', 'wait', '--for=delete', 'pod', '-l', 'app=hsm-bouncy', '--timeout=120s')
            confirm_outage(prefix, p11)
            check()
        finally:
            lab.kube('-n', 'openbao', 'scale', 'deployment/hsm-bouncy', '--replicas=1')
            lab.kube('-n', 'openbao', 'rollout', 'status', 'deployment/hsm-bouncy', '--timeout=180s')
            restart_bao()

    def failover(check):
        # Hold recreation until crypto has succeeded through a different raft member.
        active = wait_active()
        pod = json.loads(lab.kube('-n', 'openbao', 'get', 'pod', active, '-o', 'json'))
        finalizers = pod['metadata'].get('finalizers', [])
        patch('pod', active, {'metadata': {'finalizers': [*finalizers, 'lab.obco.dev/failover-hold']}})
        try:
            lab.kube('-n', 'openbao', 'delete', 'pod', active, '--grace-period=1', '--wait=false')
            wait_active(exclude=active)
            check()
        finally:
            patch('pod', active, {'metadata': {'finalizers': finalizers}})
            lab.kube('-n', 'openbao', 'rollout', 'status', 'statefulset/openbao', '--timeout=180s')


    print(profile + ': provider initialised; exercising operator-managed external keys', flush=True)
    exercise.run(profile, {'plugin': 'pkcs11', 'lib': profile, 'token_label': 'obco-hsm', 'pin': pin}, public, restart, lambda: provider_check(prefix, p11),
                 mappings={'aes': {'label': 'hsm-aes', 'mechanism': 'CKM_AES_GCM'}, 'signing': {'label': 'hsm-signing', 'mechanism': 'CKM_ECDSA'}},
                 outage=outage if profile == 'bouncyhsm' else None, failover=failover if profile == 'bouncyhsm' else None)


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except Exception as error:
        print('HSM CI failed during ' + exercise.STAGE + ': ' + (str(error) if isinstance(error, exercise.HarnessError) else type(error).__name__) + '; provider/API payloads withheld', file=sys.stderr)
        sys.exit(1)
