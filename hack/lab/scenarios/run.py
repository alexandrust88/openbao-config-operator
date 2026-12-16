"""Reconcile the selected Git revision once, then check Kubernetes and OpenBao independently."""
import json
import os
from pathlib import Path
import subprocess
import sys

LAB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LAB / 'gitops'), str(LAB)]
import common
import flux
import identity
import approle
import cert_auth
import credentials
import mfa
import provider
import radius

ROOT = LAB.parents[1]
CONFIG = ROOT / 'gitops/scenarios'
TESTS = ROOT / 'test/chainsaw'


def synced(h, name):
    source = h.get('gitrepositories.source.toolkit.fluxcd.io', flux.SOURCE, flux.NAMESPACE, missing_ok=True)
    revision = source.get('status', {}).get('artifact', {}).get('revision', '')
    if not flux.ready(source) or not flux.matches_revision(revision, h.revision):
        return False
    app = h.get('kustomizations.kustomize.toolkit.fluxcd.io', name, flux.NAMESPACE, missing_ok=True)
    return flux.ready(app) and app.get('status', {}).get('lastAppliedRevision') == revision


def rendered(app):
    resources = common.run([str(ROOT / 'bin/kustomize'), 'build', str(ROOT / app['spec']['path'])])
    return json.loads(common.run([str(ROOT / 'bin/yq'), 'ea', '-o=json', '[.]', '-'], data=resources))


def verify(h, app):
    name = app['metadata']['name']
    common.eventually(lambda: synced(h, name), name + ' at ' + h.revision, timeout=360)
    identity.wait_ready(rendered(app), timeout=180)

def main():
    h = common.Harness()
    if h.context != 'kind-openbao-config-operator-lab' or not os.environ.get('KUBECONFIG'):
        raise RuntimeError('requires the disposable lab kubeconfig')
    flux.install_controllers(h)
    h.apply(common.load_yaml(CONFIG / 'rbac.yaml'))
    h.apply(flux.bootstrap(h)[1])
    apps = common.load_yaml(CONFIG / 'flux.yaml')['items']
    probes = {'approle': approle, 'cert-auth': cert_auth, 'credentials': credentials, 'mfa': mfa, 'radius': radius,
              'provider': provider}
    modules = [probes[Path(app['spec']['path']).name] for app in apps]
    failed = []
    try:
        for app, module in zip(apps, modules, strict=True):
            name = app['metadata']['name']
            try:
                module.prepare()
                h.apply(app)
            except Exception as error:
                print(f'{name} setup failed ({type(error).__name__})', file=sys.stderr)
                failed.append(name)
        for app, module in zip(apps, modules, strict=True):
            name = app['metadata']['name']
            if name in failed:
                continue
            phase = 'reconciliation'
            try:
                verify(h, app)
                phase = 'probe'
                module.test()
                print(name + ' passed at ' + h.revision)
            except Exception as error:
                # Third-party errors may include response payloads.
                print(f'{name} {phase} failed ({type(error).__name__})', file=sys.stderr)
                failed.append(name)
        subprocess.run(['chainsaw', 'test', '--config', str(TESTS / '.chainsaw.yaml'),
                        '--kube-context', h.context, '--report-path', os.environ.get('RUNNER_TEMP', str(ROOT / '.tmp')),
                        str(TESTS)], check=True)
    finally:
        for module in reversed(modules):
            if hasattr(module, 'cleanup'):
                module.cleanup()
    if failed:
        raise SystemExit('Failed application checks: ' + ', '.join(failed))


if __name__ == '__main__':
    main()
