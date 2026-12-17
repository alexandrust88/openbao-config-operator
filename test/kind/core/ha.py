"""Cross-check raft leadership, Service routing and persistence during failover."""
import json
import os
import subprocess
import sys
import time

BAO = os.environ.get('E2E_BAO_NAMESPACE', 'openbao')
MANAGER = os.environ.get('E2E_OPERATOR_NAMESPACE', 'openbao-config-operator')
LEASE = 'openbao-config-operator.openbaoconfig.io'


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def get(namespace, *args):
    return json.loads(output('kubectl', '-n', namespace, 'get', *args, '-o', 'json'))


def eventually(check, timeout=150):
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = check()
            if result:
                return result
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise TimeoutError(check.__name__)
        time.sleep(2)


def routed_leader(pods, endpoints):
    if len(pods) != 3:
        return None
    leaders = []
    for pod in pods:
        meta = pod['metadata']
        if meta.get('deletionTimestamp') or not any(
                c['type'] == 'Ready' and c['status'] == 'True' for c in pod['status'].get('conditions', [])):
            return None
        if meta['labels'].get('openbao-active') == 'true':
            leaders.append(meta['name'])
    ready = [e for e in endpoints if e.get('conditions', {}).get('ready')]
    if len(leaders) != 1 or not ready:
        return None
    for endpoint in ready:
        target = endpoint.get('targetRef', {})
        if endpoint['conditions'].get('terminating') or target.get('kind') != 'Pod' or target.get('name') != leaders[0]:
            return None
    return leaders[0]


def topology(replaced_uid=None):
    pods = get(BAO, 'pods', '-l', 'app.kubernetes.io/name=openbao')['items']
    if replaced_uid and any(pod['metadata']['uid'] == replaced_uid for pod in pods):
        return None
    slices = get(BAO, 'endpointslices', '-l', 'kubernetes.io/service-name=openbao-active')['items']
    active = routed_leader(pods, [e for s in slices for e in (s.get('endpoints') or [])])
    if active:
        for pod in pods:
            name = pod['metadata']['name']
            leader = output('kubectl', '-n', BAO, 'exec', name, '--', 'env',
                            'BAO_ADDR=https://127.0.0.1:8200', 'BAO_CACERT=/openbao/tls/ca.crt',
                            'BAO_SKIP_VERIFY=false', 'bao', 'read', '-field=is_self', 'sys/leader')
            if leader != str(name == active).lower():
                return None
    return active


def verify_tls():
    eventually(topology)
    for settings, expected in [
        (['BAO_CACERT=/openbao/tls/ca.crt', 'BAO_TLS_SERVER_NAME=wrong-hostname.invalid'],
         ['x509', 'wrong-hostname.invalid']),
        (['BAO_CACERT=', 'BAO_CAPATH='], ['certificate signed by unknown authority']),
    ]:
        result = subprocess.run(['kubectl', '-n', BAO, 'exec', 'statefulset/openbao', '--', 'env',
                                 'BAO_ADDR=' + os.environ['E2E_BAO_ADDR'], 'BAO_SKIP_VERIFY=false',
                                 *settings, 'bao', 'read', 'sys/leader'], text=True, capture_output=True, timeout=30)
        if not result.returncode or not all(msg in result.stderr + result.stdout for msg in expected):
            raise RuntimeError('expected TLS validation failure: ' + expected[0])


def failover():
    active = eventually(topology)
    uid = get(BAO, 'pod', active)['metadata']['uid']

    def snapshot():
        return (get(BAO, 'pvc', 'data-' + active)['metadata']['uid'],
                output('e2e-bao', '-', 'read', '-field=cluster_id', 'sys/health'),
                output('e2e-bao', '-', 'read', '-field=current_version', 'secret/metadata/e2e/app'))

    before = snapshot()
    output('kubectl', '-n', BAO, 'delete', 'pod', active, '--wait=false')

    def elected():
        pods = get(BAO, 'pods', '-l', 'app.kubernetes.io/name=openbao,openbao-active=true')['items']
        return len(pods) == 1 and pods[0]['metadata']['name'] != active

    eventually(elected)
    eventually(lambda: topology(uid))
    if not all(before) or get(BAO, 'pod', active)['metadata']['uid'] == uid or snapshot() != before:
        raise RuntimeError('expected a replacement pod with the original PVC, cluster and KV version')


def manager():
    def holder():
        return get(MANAGER, 'lease', LEASE)['spec'].get('holderIdentity', '')

    previous = eventually(holder)
    pod, separator, identity = previous.partition('_')
    if not separator or not identity:
        raise RuntimeError('invalid manager lease identity')
    output('kubectl', '-n', MANAGER, 'delete', 'pod', pod, '--wait=false')
    eventually(lambda: holder() not in ('', previous))


if __name__ == '__main__':
    if sys.argv[1] == 'topology':
        previous_uid = sys.argv[2] if len(sys.argv) > 2 else None
        print(eventually(lambda: topology(previous_uid), timeout=300))
    else:
        {'tls': verify_tls, 'raft': failover, 'manager': manager}[sys.argv[1]]()
