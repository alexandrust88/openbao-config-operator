"""Check the admitted pods and effective permissions of the manager identity."""
import json
import os
import subprocess

from ha import get, LEASE, MANAGER

PERMISSIONS = [
    (True, "create", "coordination.k8s.io", "leases", "", MANAGER, ""),
    (True, "get", "coordination.k8s.io", "leases", "", MANAGER, LEASE),
    (True, "update", "coordination.k8s.io", "leases", "", MANAGER, LEASE),
    (True, "get", "", "configmaps", "", "e2e-tenant", "ca"),
    (True, "get", "", "secrets", "", "e2e-tenant", "input"),
    (True, "create", "", "serviceaccounts", "token", "e2e-tenant", "tenant"),
    (True, "patch", "sys.obco.dev", "aclpolicies", "status", "e2e-tenant", "example"),
    (False, "get", "coordination.k8s.io", "leases", "", MANAGER, "other"),
    (False, "update", "coordination.k8s.io", "leases", "", MANAGER, "other"),
    (False, "delete", "coordination.k8s.io", "leases", "", MANAGER, LEASE),
    (False, "list", "coordination.k8s.io", "leases", "", MANAGER, ""),
    (False, "create", "coordination.k8s.io", "leases", "", "e2e-tenant", ""),
    (False, "update", "", "configmaps", "", MANAGER, "ca"),
    (False, "delete", "", "secrets", "", "e2e-tenant", "input"),
    (False, "create", "", "pods", "", MANAGER, ""),
    (False, "create", "", "pods", "exec", MANAGER, "manager"),
    (False, "create", "rbac.authorization.k8s.io", "clusterrolebindings", "", "", ""),
]


def check_permissions():
    for allowed, verb, group, resource, subresource, namespace, name in PERMISSIONS:
        attrs = dict(verb=verb, group=group, resource=resource, subresource=subresource, namespace=namespace, name=name)
        request = {
            'apiVersion': 'authorization.k8s.io/v1', 'kind': 'SubjectAccessReview',
            'spec': {
                'user': f'system:serviceaccount:{MANAGER}:{MANAGER}',
                'groups': ['system:authenticated', 'system:serviceaccounts', f'system:serviceaccounts:{MANAGER}'],
                'resourceAttributes': attrs,
            },
        }
        review = subprocess.check_output(
            ['kubectl', 'create', '--raw', '/apis/authorization.k8s.io/v1/subjectaccessreviews', '-f', '-'],
            input=json.dumps(request), text=True, timeout=20)
        status = json.loads(review)['status']
        if status.get('evaluationError') or status['allowed'] is not allowed:
            raise RuntimeError(f'unexpected authorization for {attrs}')


def check_pods():
    pods = get(MANAGER, 'pods', '-l', f'app.kubernetes.io/instance={MANAGER}')['items']
    running = [p for p in pods if not p['metadata'].get('deletionTimestamp')]
    if len(running) != 2:
        raise RuntimeError('expected two manager pods')
    for pod in running:
        spec = pod['spec']
        context = spec['securityContext']
        container, = spec['containers']
        security = container['securityContext']
        if not all((
            any(c['type'] == 'Ready' and c['status'] == 'True' for c in pod['status']['conditions']),
            spec['serviceAccountName'] == MANAGER, spec['automountServiceAccountToken'] is True,
            not any(spec.get(k) for k in ('hostPID', 'hostIPC', 'hostNetwork', 'initContainers', 'ephemeralContainers')),
            not any('hostPath' in volume for volume in spec['volumes']),
            context['runAsNonRoot'] is True, context['runAsUser'] == context['runAsGroup'] == 65532,
            container['name'] == 'manager', container['image'] == os.environ['E2E_IMG'],
            container['imagePullPolicy'] == 'Never', security['allowPrivilegeEscalation'] is False,
            security['privileged'] is False, security['readOnlyRootFilesystem'] is True,
            security['runAsNonRoot'] is True, security['seccompProfile']['type'] == 'RuntimeDefault',
            not security['capabilities'].get('add'), 'ALL' in security['capabilities']['drop'],
        )):
            raise RuntimeError('manager pod security mismatch: ' + pod['metadata']['name'])


if __name__ == '__main__':
    check_pods()
    check_permissions()
