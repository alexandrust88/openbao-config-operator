"""One disposable kind cluster, one operator build and serial, independently reported profiles."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ORDER = ('applications', 'ownership', 'audit', 'transit', 'rabbitmq', 'eso', 'identity', 'authentik',
         'zitadel', 'pki', 'groups', 'ldap', 'freeipa', 'db-postgresql', 'db-mysql', 'db-mariadb',
         'db-cassandra', 'db-influxdb', 'db-valkey')
CONTEXT = 'kind-openbao-config-operator-lab'
BROWSER = {'identity', 'authentik', 'zitadel', 'ldap', 'groups'}


def selected(raw):
    profiles = json.loads(raw)
    if not isinstance(profiles, list) or not profiles or any(p not in ORDER for p in profiles):
        raise ValueError('invalid integration lab selection')
    return [p for p in ORDER if p in profiles]


def validate(profiles):
    suites = {p for p in profiles if p in ('pki', 'audit', 'groups', 'ownership', 'rabbitmq', 'freeipa', 'eso')}
    if 'applications' in profiles:
        suites.update(('scenarios', 'plugins'))
    if 'ldap' in profiles:
        suites.add('federation')
    if {'ldap', 'freeipa'}.intersection(profiles):
        suites.update(('plugins', 'combined'))
    if BROWSER.intersection(profiles):
        subprocess.run([sys.executable, '-B', 'hack/lab/test_keycloak_oidc.py',
                        'KeycloakOIDCTests.test_browser_image_matches_locked_playwright'], check=True)
    if 'freeipa' in profiles:
        subprocess.run(['podman', '--version'], check=True)
    for suite in sorted(suites):
        args = ['-s', 'hack/lab', '-p', 'test_eso.py'] if suite == 'eso' else ['-s', 'hack/lab/' + suite]
        subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', *args], check=True)


def profile_command(profile):
    if profile == 'applications':
        return [sys.executable, '-Bu', 'hack/lab/scenarios/run.py']
    if profile.startswith('db-'):
        return ['make', 'lab-database', 'DATABASE_PROFILE=' + profile[3:]]
    # The browser-deps action has already installed the locked dependencies.
    return ['make', 'LAB_BROWSER_READY=true', 'lab-' + profile]


def retire(profile):
    # Only workloads on the fresh CI cluster are removed. Keep OpenBao and its CRs for diagnostics.
    if profile == 'freeipa':
        subprocess.run(['hack/lab/freeipa/down.sh'], check=True)
        return
    if profile in ('identity', 'groups'):
        targets = ['-n', 'obco-lab-identity', 'deployment/keycloak', 'service/keycloak']
    elif profile.startswith('db-') or profile in ('authentik', 'zitadel'):
        namespace = 'obco-' + profile if profile.startswith('db-') else 'obco-lab-' + profile
        targets = ['namespace', namespace]
    else:
        return
    subprocess.run(['kubectl', '--context', CONTEXT, 'delete', *targets, '--ignore-not-found', '--timeout=120s'], check=True)


def combine_reports(directory, profiles, failed):
    report = ET.Element('testsuites', name='shared-kind-lab')
    for profile in profiles:
        source = directory / 'lab-reports' / (profile + '.xml')
        try:
            suites = ET.parse(source).findall('testsuite')
        except (FileNotFoundError, ET.ParseError):
            suites = []
        for suite in suites:
            suite.set('name', profile + '/' + suite.get('name', 'unnamed'))
            report.append(suite)
        cases = [case for suite in suites for case in suite.findall('testcase')]
        failure = any(case.find(tag) is not None for case in cases for tag in ('failure', 'error'))
        if not cases or failure or any(case.find('skipped') is not None for case in cases):
            if profile not in failed:
                failed.append(profile)
        if profile in failed and not failure:
            suite = ET.SubElement(report, 'testsuite', name=profile, tests='1', failures='1')
            case = ET.SubElement(suite, 'testcase', name='profile-lifecycle')
            ET.SubElement(case, 'failure', message='See profile log for setup, execution or cleanup failure')
    for attr, tag in [('tests', 'testcase'), ('failures', 'failure'), ('errors', 'error'), ('skipped', 'skipped')]:
        report.set(attr, str(len(report.findall('.//' + tag))))
    ET.ElementTree(report).write(directory / 'lab-junit.xml', encoding='utf-8', xml_declaration=True)


def run(profiles):
    if os.environ.get('LAB_CONTEXT') != CONTEXT or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('the shared suite requires the disposable GitHub runner context')
    if CONTEXT[5:] in subprocess.check_output(['bin/kind', 'get', 'clusters'], text=True).splitlines():
        raise RuntimeError('refusing to reuse a pre-existing cluster')
    if os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            print('created=true', file=output)
    os.environ['KUBECONFIG'] = str(Path('.tmp/lab', CONTEXT[5:], 'kubeconfig').resolve())
    subprocess.run(['hack/lab/up.sh', 'raft'], check=True)
    with ExitStack() as processes:
        run_profiles(profiles, processes)


def run_profiles(profiles, processes):
    freeipa = None
    failed, elapsed = [], {}
    for profile in profiles:
        start = time.monotonic()
        print(f'Running lab profile {profile}', flush=True)
        # Only the rootless directory server can start early. Plugin rollout mutates shared OpenBao.
        if profile == 'pki' and 'freeipa' in profiles:
            freeipa = processes.enter_context(subprocess.Popen(
                [sys.executable, '-Bu', 'hack/lab/freeipa/server.py', 'up']))
        phase = 'plugin build'
        try:
            if profile == 'applications':
                subprocess.run(['hack/lab/plugins/build-image.sh'], check=True, env=dict(os.environ, LAB_RADIUS='true'))
                phase = 'plugin rollout'
                subprocess.run([sys.executable, '-B', 'hack/lab/plugins/rollout.py'], check=True)
                os.environ['LAB_PLUGINS_INSTALLED'] = 'true'
            env = None
            if profile == 'freeipa' and freeipa is not None:
                phase = 'directory setup'
                status = freeipa.wait()
                if status:
                    raise subprocess.CalledProcessError(status, freeipa.args)
                env = dict(os.environ, LAB_FREEIPA_READY='true')
            phase = 'scenario'
            subprocess.run(profile_command(profile), check=True, env=env)
            if profile == 'ldap':
                os.environ['LAB_LDAP_INSTALLED'] = 'true'
        except subprocess.CalledProcessError as error:
            print(f'::error::{profile} failed during {phase} (exit {error.returncode})')
            failed.append(profile)
        finally:
            try:
                retire(profile)
            except subprocess.CalledProcessError as error:
                print(f'::error::{profile} failed during cleanup (exit {error.returncode})')
                if profile not in failed:
                    failed.append(profile)
            elapsed[profile] = time.monotonic() - start
    combine_reports(Path(os.environ['RUNNER_TEMP']), profiles, failed)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
        print('\n| Profile | Result | Seconds |\n|---|---|---:|', file=summary)
        for profile in profiles:
            result = 'failed' if profile in failed else 'passed'
            print(f'| {profile} | {result} | {elapsed[profile]:.0f} |', file=summary)
    if failed:
        raise SystemExit('Failed profiles: ' + ', '.join(failed))


if __name__ == '__main__':
    {'validate': validate, 'run': run}[sys.argv[1]](selected(os.environ['PROFILES']))
