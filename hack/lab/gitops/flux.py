"""Install Flux and reconcile the disposable GitOps regression repository."""
import json
import os
import re

import common

# The operator image must bundle the distribution selected in flux-instance.yaml.
OPERATOR_VERSION = '0.65.0'
OPERATOR_DIGEST = 'sha256:5621f0e4df2aa9864ca3419ab60a288d7ccc413d546e72d21eb29d037bc2c464'
CHART_DIGEST = 'sha256:dd38b33792591c23b44e12a1ec437b0ce964793d98533fb481fb83ff9cbc05be'
NAMESPACE = 'flux-system'
SOURCE = 'openbao-config-operator'
EXAMPLES = common.ROOT / 'gitops/flux'


def load(relative):
    return json.loads(common.run([os.environ.get('YQ', str(common.ROOT / 'bin/yq')), '-o=json', '.', str(EXAMPLES / relative)]))


def health_expressions():
    roots = load('bootstrap/kustomizations.yaml')['items']
    return next(item for item in roots if item['metadata']['name'] == 'config')['spec']['healthCheckExprs']


def bootstrap(h):
    source = load('bootstrap/source.yaml')
    source['spec']['url'] = h.public_url
    if h.revision != 'main':
        if not re.fullmatch(r'[0-9a-f]{40}', h.revision):
            raise ValueError('GitOps revision must be main or an exact commit SHA')
        source['spec']['ref'] = {'commit': h.revision}
    return [load('bootstrap/rbac.yaml'), source, load('bootstrap/kustomizations.yaml')]


def install_controllers(h):
    common.run([str(common.ROOT / 'bin/helm'), 'upgrade', '--install', 'flux-operator',
                'oci://ghcr.io/controlplaneio-fluxcd/charts/flux-operator@' + CHART_DIGEST,
                '--set-string', 'image.tag=v' + OPERATOR_VERSION + '@' + OPERATOR_DIGEST,
                '--kube-context', h.context, '--namespace', NAMESPACE, '--create-namespace', '--wait', '--timeout', '3m'])
    instance = load('flux-instance.yaml')
    print(f"Waiting for Flux {instance['spec']['distribution']['version']} bundled in operator {OPERATOR_VERSION}", flush=True)
    h.apply(instance)
    h.kubectl('-n', NAMESPACE, 'wait', '--for=condition=Ready', 'fluxinstance/flux', '--timeout=300s')


def install(h):
    install_controllers(h)
    for resource in bootstrap(h):
        h.apply(resource)


def ready(resource):
    generation = resource.get('metadata', {}).get('generation')
    return generation is not None and any(
        c.get('type') == 'Ready' and c.get('status') == 'True' and c.get('observedGeneration') == generation
        for c in resource.get('status', {}).get('conditions', []))


def wait(h, revision, phase='all'):
    if phase not in ('all', 'infrastructure'):
        raise ValueError('Unknown Flux wait phase')
    names = ['openbao', 'operator'] + (['config'] if phase == 'all' else [])
    def converged():
        source = h.get('gitrepositories.source.toolkit.fluxcd.io', SOURCE, NAMESPACE, missing_ok=True)
        if not ready(source) or not matches_revision(source.get('status', {}).get('artifact', {}).get('revision', ''), revision):
            return False
        source_revision = source['status']['artifact']['revision']
        for name in names:
            value = h.get('kustomizations.kustomize.toolkit.fluxcd.io', name, NAMESPACE, missing_ok=True)
            if not ready(value) or value.get('status', {}).get('lastAppliedRevision') != source_revision:
                return False
        for name in ('openbao', 'openbao-config-operator'):
            release = h.get('helmreleases.helm.toolkit.fluxcd.io', name, NAMESPACE, missing_ok=True)
            if not ready(release):
                return False
        return True
    common.eventually(converged, 'Flux ' + phase + ' health and exact Git revision', timeout=600)


def matches_revision(actual, requested):
    if requested == 'main':
        return actual.startswith(('main@sha1:', 'refs/heads/main@sha1:'))
    return actual == 'sha1:' + requested or actual.endswith('@sha1:' + requested)
