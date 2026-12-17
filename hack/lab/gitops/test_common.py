"""Check public-source trust boundaries and real static configuration contracts."""
import importlib.util
import io
import urllib.request
import urllib.response
from email.message import Message
import os
import subprocess
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('gitops_common', Path(__file__).with_name('common.py'))
common = importlib.util.module_from_spec(spec)
spec.loader.exec_module(common)


class BaoRedirectTests(unittest.TestCase):
    def test_redirects_return_error_without_forwarding_token(self):
        class RedirectEndpoint(urllib.request.HTTPSHandler):
            handler_order = 100

            def __init__(self, code):
                super().__init__()
                self.code = code
                self.requests = []

            def https_open(self, request):
                self.requests.append(request)
                headers = Message()
                headers['Location'] = 'https://foreign.example.invalid/collect'
                response = urllib.response.addinfourl(io.BytesIO(b''), headers, request.full_url, self.code)
                response.msg = 'Redirect'
                return response

        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code), patch.object(common.ssl, 'create_default_context', return_value=None):
                bao = common.Bao(12345, 'unused-test-ca', 'FAKE-TEST-TOKEN')
                endpoint = RedirectEndpoint(code)
                bao.opener.add_handler(endpoint)
                self.assertEqual(bao.request('root', 'GET', 'probe'), (code, {}))
                self.assertEqual(len(endpoint.requests), 1)
                self.assertEqual(endpoint.requests[0].full_url, 'https://127.0.0.1:12345/v1/probe')
                self.assertEqual(endpoint.requests[0].get_header('X-vault-token'), 'FAKE-TEST-TOKEN')


class FixtureTests(unittest.TestCase):
    def test_public_kustomizations_render_without_secrets(self):
        yq = os.environ.get('YQ', str(common.ROOT / 'bin/yq'))
        paths = sorted((common.ROOT / 'gitops').rglob('kustomization.yaml'))
        paths.append(common.ROOT / 'examples/quickstart/kustomization.yaml')
        for path in paths:
            with self.subTest(directory=path.parent.relative_to(common.ROOT)):
                manifests = common.run(['kubectl', 'kustomize', str(path.parent)])
                kinds = common.run([yq, '.kind', '-'], data=manifests)
                self.assertNotIn('Secret', kinds.splitlines())

    def test_bootstrap_supplies_only_the_runtime_token_to_the_connection(self):
        harness = object.__new__(common.Harness)
        with patch.object(harness, 'apply') as apply, patch.object(harness, 'get', return_value={'data': {'ca.crt': 'fixture'}}) as get:
            token = harness.bootstrap()
            harness.connect_credentials(token)
        get.assert_called_once_with('configmap', 'openbao-ca', 'openbao')
        secrets = {call.args[0]['metadata']['name']: call.args[0]['stringData']
                   for call in apply.call_args_list if call.args[0]['kind'] == 'Secret'}
        self.assertTrue(token)
        self.assertEqual(set(secrets['gitops-bootstrap']), {'token'})
        self.assertTrue(secrets['openbao-e2e']['token'] == token == secrets['gitops-bootstrap']['token'])

    def test_namespace_and_credential_contract(self):
        objects = common.fixtures()
        self.assertEqual(len(objects), 13)
        for obj in objects:
            self.assertEqual(obj['spec'].get('openbaoNamespace'), 'gitops-team' if obj['metadata']['name'].startswith('child-') else None)
            self.assertNotEqual(obj['kind'], 'Secret')
            self.assertEqual(obj['spec']['deletionPolicy'], 'Orphan')
        self.assertIn('gitops-kv/metadata/app/*', common.policy())
        self.assertNotIn('"update"', common.policy())

    def test_only_first_raft_pod_loads_initialization(self):
        values = common.load_yaml(common.ROOT / 'gitops/openbao/values.yaml')['server']
        self.assertNotIn('initialize', values['ha']['raft']['config'])
        init = common.load_yaml(common.ROOT / 'gitops/openbao/bootstrap/init.yaml')
        self.assertIn('initialize "lab"', init['data']['init.hcl'])
        for ordinal, expected in ((0, '1'), (1, '0'), (2, '0')):
            result = subprocess.check_output(['sh', '-c', 'set -- ' + values['extraArgs'] + '; printf "%s" "$#"'],
                                             env={**os.environ, 'HOSTNAME': 'openbao-' + str(ordinal)}, text=True)
            self.assertEqual(result, expected)

    def test_ondelete_statefulset_requires_current_generation_and_all_replicas(self):
        value = {'metadata': {'generation': 2}, 'spec': {'replicas': 3, 'updateStrategy': {'type': 'OnDelete'}},
                 'status': {'observedGeneration': 2, 'readyReplicas': 3}}
        self.assertTrue(common.statefulset_ready(value))
        value['status']['observedGeneration'] = 1
        self.assertFalse(common.statefulset_ready(value))
        value['status']['observedGeneration'] = 2
        value['status']['readyReplicas'] = 2
        self.assertFalse(common.statefulset_ready(value))
        value['spec']['replicas'] = 0
        value['status']['readyReplicas'] = 0
        self.assertFalse(common.statefulset_ready(value))
        self.assertFalse(common.statefulset_ready({}))

    def test_no_shared_context(self):
        with patch.dict(os.environ, {'LAB_CONTEXT': 'production'}):
            with self.assertRaises(ValueError): common.Harness()

    def test_public_github_repository_only(self):
        for url in ('http://github.com/a/b.git', 'https://token@github.com/a/b.git', 'https://example.com/a/b.git',
                    'https://github.com/a/b.git?token=private'):
            with patch.dict(os.environ, {'LAB_CONTEXT': 'kind-test', 'GITOPS_REPOSITORY': url}):
                with self.assertRaises(ValueError): common.Harness()

    def test_main_resolves_to_exact_public_commit(self):
        sha = 'a' * 40
        env = {'LAB_CONTEXT': 'kind-test', 'GITOPS_REPOSITORY': 'https://github.com/owner/repo.git', 'GITOPS_REVISION': 'main'}
        with patch.dict(os.environ, env), patch.object(common, 'run', return_value=sha + '\trefs/heads/main\n') as run:
            h = common.Harness()
        self.assertEqual(h.revision, sha)
        self.assertIn('credential.helper=', run.call_args.args[0])
        self.assertIn('http.extraHeader=', run.call_args.args[0])
        with patch.dict(os.environ, env), patch.object(common, 'run', return_value=''):
            with self.assertRaises(RuntimeError): common.Harness()

    def test_sha_does_not_require_git_lookup(self):
        with patch.dict(os.environ, {'LAB_CONTEXT': 'kind-test', 'GITOPS_REVISION': 'b' * 40}), patch.object(common, 'run') as run:
            self.assertEqual(common.Harness().revision, 'b' * 40)
            run.assert_not_called()

    def test_current_ready_without_synced_is_not_success(self):
        h = object.__new__(common.Harness)
        current = {'metadata': {'generation': 2}, 'status': {'conditions': [
            {'type': 'Ready', 'status': 'True', 'observedGeneration': 2},
            {'type': 'Synced', 'status': 'True', 'observedGeneration': 1}]}}
        h.get = lambda *args, **kwargs: current
        with patch.object(common, 'fixtures', return_value=[common.fixtures()[0]]), patch.object(common, 'eventually') as poll:
            h.wait_resources()
            check = poll.call_args.args[0]
            self.assertFalse(check())
            current['status']['conditions'][1]['observedGeneration'] = 2
            self.assertTrue(check())

    def test_failed_namespace_denial_revokes_login_and_fails(self):
        class Bao:
            calls = []
            def request(self, tenant, method, path, payload=None, token=None):
                self.calls.append((tenant, method, path, token))
                if path.endswith('/role-id'): return 200, {'data': {'role_id': 'fixture'}}
                if path.endswith('/secret-id'): return 200, {'data': {'secret_id': 'fixture'}}
                if path.endswith('/login'): return 200, {'auth': {'client_token': 'fixture'}}
                if path == 'auth/token/revoke-self': return 204, {}
                if token is None: return 200, {}
                if method == 'LIST': return 200, {'data': {'keys': ['probe']}}
                if method == 'GET' and path == 'gitops-kv/data/app/probe':
                    return 200, {'data': {'data': {'value': 'gitops-public-probe'}}}
                return 403, {}
        bao = Bao()
        with self.assertRaisesRegex(RuntimeError, 'crossed the namespace boundary'):
            common.assert_role_access(bao, 'root')
        self.assertEqual(bao.calls[-1], ('root', 'POST', 'auth/token/revoke-self', 'fixture'))
