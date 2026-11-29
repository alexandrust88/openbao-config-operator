#!/usr/bin/env python3
"""CI-only PKCS#11 provider installation on the disposable raft lab."""
import base64
import json
import os
from pathlib import Path
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab
import exercise

PLUGIN_SHA = {'amd64': '96fefa80e721551725ea01be79b0dae0f3951f15f01291fd87846d5e45475be6',
              'arm64': '7654edf4f5438e0d798ef6f369526f99722c2c2cab3c83b741539e120348b213'}


def patch(kind, name, payload):
    lab.kube('-n', 'openbao', 'patch', kind, name, '--type=merge', '--patch-file=/dev/stdin', data=json.dumps(payload))


def plugin_config(alias, library, env, arch):
    return '\nplugin_directory = "/plugins"\nplugin_auto_register = true\nplugin_auto_download = false\n' + \
        'plugin "kms" "pkcs11" {\n  command = "pkcs11"\n  sha256sum = ' + json.dumps(PLUGIN_SHA[arch]) + \
        '\n  args = ' + json.dumps(['-alias=' + alias + '=' + library]) + '\n  env = ' + json.dumps(env) + '\n}\n'


def rollout(image, alias, library, env, secret_mount=None):
    config = json.loads(lab.kube('-n', 'openbao', 'get', 'configmap', 'openbao', '-o', 'json'))['data']['server.hcl']
    if 'plugin_directory' in config or 'plugin "kms"' in config:
        raise RuntimeError('HSM CI requires fresh raft profile without existing plugin configuration')
    nodes = json.loads(lab.kube('get', 'nodes', '-o', 'json'))['items']
    arch = nodes[0]['status']['nodeInfo']['architecture']
    patch('configmap', 'openbao', {'data': {'server.hcl': config + plugin_config(alias, library, env, arch)}})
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
    print(profile + ': preparing provider and raft topology', flush=True)
    pin, so_pin = secrets.token_hex(16), secrets.token_hex(16)
    lab.apply([lab.secret('hsm-client', 'openbao', {'pin': pin, 'so-pin': so_pin})])
    library = '/usr/local/lib/bouncy.so' if profile == 'bouncyhsm' else '/usr/local/lib/softhsm/libsofthsm2.so'
    env = ['BOUNCY_HSM_CFG_STRING=Server=hsm-bouncy.openbao.svc; Port=8765;'] if profile == 'bouncyhsm' else ['SOFTHSM2_CONF=/etc/softhsm/softhsm2.conf']
    if profile == 'softhsm':
        single_node()
    else:
        bouncy_deploy(os.environ['LAB_BOUNCY_IMAGE'])
    print(profile + ': rolling out pinned OpenBao plugin image', flush=True)
    rollout(os.environ['LAB_HSM_IMAGE'], profile, library, env, ('hsm-client', '/run/hsm'))
    print(profile + ': initialising PKCS11 token', flush=True)
    if profile == 'bouncyhsm':
        body = {'IsHwDevice': True, 'IsRemovableDevice': False, 'Description': 'CI operator external keys',
                'Token': {'Label': 'obco-hsm', 'SerialNumber': 'obco-ci', 'SimulateHwRng': False, 'SimulateHwMechanism': False,
                          'SimulateQualifiedArea': False, 'SimulateProtectedAuthPath': False, 'SpeedMode': 'WithoutRestriction', 'UserPin': pin, 'SoPin': so_pin}}
        execute("curl -fsS http://hsm-bouncy:8080/Slot -H 'Content-Type: application/json' --data-binary @- >/dev/null", json.dumps(body))
    else:
        execute('mkdir -p /openbao/data/hsm-tokens; softhsm2-util --init-token --free --label obco-hsm --pin "$(cat /run/hsm/pin)" --so-pin "$(cat /run/hsm/so-pin)" >/dev/null 2>&1')
    prefix = 'export ' + ' '.join("'" + x + "'" for x in env) + '; '
    p11 = 'pkcs11-tool --module ' + library + ' --token-label obco-hsm --login --pin "$(cat /run/hsm/pin)" '
    print(profile + ': checking invalid and valid PIN in independent sessions', flush=True)
    execute(prefix + 'wrong_pin=$(openssl rand -hex 16); '
            'if failure=$(pkcs11-tool --module ' + library + ' --token-label obco-hsm '
            '--login --pin "$wrong_pin" --list-objects 2>&1); then exit 1; fi; '
            'case "$failure" in *CKR_PIN_INCORRECT*) ;; *) exit 1 ;; esac; '
            'unset wrong_pin failure; ' + p11 + '--list-objects >/dev/null 2>&1')
    print(profile + ': generating persistent provider keys', flush=True)
    execute(prefix + p11 + '--keygen --key-type AES:32 --label hsm-aes --id 01 --sensitive >/dev/null 2>&1; ' + p11 + '--keypairgen --key-type EC:prime256v1 --label hsm-signing --id 02 --sensitive >/dev/null 2>&1')
    public = base64.b64decode(execute(prefix + p11 + '--read-object --type pubkey --label hsm-signing 2>/dev/null | base64 -w0'))

    def restart():
        if profile == 'bouncyhsm':
            lab.kube('-n', 'openbao', 'rollout', 'restart', 'deployment/hsm-bouncy')
            lab.kube('-n', 'openbao', 'rollout', 'status', 'deployment/hsm-bouncy', '--timeout=180s')
        restart_bao()

    def provider_check():
        execute(prefix + 'printf independent-provider-survival | openssl dgst -sha256 -binary > /tmp/hsm-message; ' + p11 + '--sign --mechanism ECDSA --label hsm-signing --input-file /tmp/hsm-message --output-file /tmp/hsm-signature >/dev/null 2>&1; ' + p11 + '--verify --mechanism ECDSA --label hsm-signing --input-file /tmp/hsm-message --signature-file /tmp/hsm-signature >/dev/null 2>&1; printf 0123456789abcdef > /tmp/hsm-plain; ' + p11 + '--encrypt --mechanism AES-ECB --label hsm-aes --input-file /tmp/hsm-plain --output-file /tmp/hsm-cipher >/dev/null 2>&1; ' + p11 + '--decrypt --mechanism AES-ECB --label hsm-aes --input-file /tmp/hsm-cipher --output-file /tmp/hsm-decrypted >/dev/null 2>&1; cmp /tmp/hsm-plain /tmp/hsm-decrypted')

    def outage(check):
        lab.kube('-n', 'openbao', 'scale', 'deployment/hsm-bouncy', '--replicas=0')
        try:
            lab.kube('-n', 'openbao', 'wait', '--for=delete', 'pod', '-l', 'app=hsm-bouncy', '--timeout=120s')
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
    exercise.run(profile, {'plugin': 'pkcs11', 'lib': profile, 'token_label': 'obco-hsm', 'pin': pin}, public, restart, provider_check,
                 mappings={'aes': {'label': 'hsm-aes', 'mechanism': 'CKM_AES_GCM'}, 'signing': {'label': 'hsm-signing', 'mechanism': 'CKM_ECDSA'}},
                 outage=outage if profile == 'bouncyhsm' else None, failover=failover if profile == 'bouncyhsm' else None)


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except Exception as error:
        print('HSM CI failed during ' + exercise.STAGE + ': ' + (str(error) if isinstance(error, exercise.HarnessError) else type(error).__name__) + '; provider/API payloads withheld', file=sys.stderr)
        sys.exit(1)
