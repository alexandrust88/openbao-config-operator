"""Offline provisioning and role-claim contracts for the disposable ZITADEL fixture."""
import json
import base64
import io
import subprocess
import unittest
from unittest.mock import patch

import zitadel


class FakeAPI:
    def __init__(self):
        self.calls = []

    def call(self, method, path, data=None):
        self.calls.append((method, path, data))
        if method == 'GET' and path == '/admin/v1/policies/login':
            return {'policy': {'allowUsernamePassword': True}}
        number = str(len(self.calls))
        return {'id': number, 'userId': number, 'userGrantId': number, 'clientId': 'client-' + number, 'clientSecret': 'fake-test-value'}


class ZitadelTests(unittest.TestCase):
    def test_complete_matrix_uses_roles_and_real_service_users(self):
        api = FakeAPI()
        state = zitadel.provision(api)
        self.assertNotEqual(state['project_id'], state['machine_project_id'])
        self.assertEqual(len(state['users']), 9)
        self.assertEqual(len(state['machine_users']), 9)
        self.assertEqual({u['group'] for u in state['users']}, {u['group'] for u in state['machine_users']})
        grants = [body for method, path, body in api.calls if path.endswith('/grants')]
        self.assertEqual(len(grants), 18)
        self.assertTrue(all(len(body['roleKeys']) == 1 and body['projectId'] in {state['project_id'], state['machine_project_id']} for body in grants))
        humans = [body for _, path, body in api.calls if path == '/v2/users/human']
        self.assertTrue(all(u['email']['isVerified'] and not u['password']['changeRequired'] for u in humans))
        app = next(body for _, path, body in api.calls if path.endswith('/apps/oidc'))
        self.assertEqual(app['redirectUris'], [zitadel.lab.CALLBACK])
        self.assertEqual(app['authMethodType'], 'OIDC_AUTH_METHOD_TYPE_BASIC')
        self.assertEqual(app['grantTypes'], ['OIDC_GRANT_TYPE_AUTHORIZATION_CODE'])
        actions = [body for _, path, body in api.calls if path == '/management/v1/actions']
        self.assertEqual(len({a['name'] for a in actions}), 2)
        self.assertTrue(all(not action['allowedToFail'] for action in actions))

    def test_role_change_requires_scoped_grant_and_restores_after_failure(self):
        fixture = zitadel.provision(FakeAPI())
        for tenant in zitadel.lab.TENANTS:
            user = next(u for u in fixture['users'] if u['namespace'] == tenant and u['role'] == 'admin')
            path = f'/management/v1/users/{user["subject"]}/grants/{user["grant_id"]}'
            grant = {'userId': user['subject'], 'projectId': fixture['project_id'], 'roleKeys': [user['group']]}
            changes = []

            def call(method, endpoint, data=None):
                self.assertEqual(endpoint, path)
                if method == 'PUT':
                    changes.append(data['roleKeys'])
                    grant.update(data)
                    return {}
                self.assertEqual(method, 'GET')
                return {'userGrant': grant}

            api = FakeAPI()
            api.call = call
            with patch.object(zitadel.lab, 'browser_login') as browser:
                zitadel.check_grant_change(api, None, fixture, tenant)
                self.assertEqual(changes, [[tenant + '-reads'], [tenant + '-admins']])
                self.assertEqual([(c.args[3], c.kwargs.get('expect_denied', False)) for c in browser.call_args_list],
                                 [('admin', True), ('read', False), ('admin', False)])
                self.assertTrue(all(c.args[4] == user for c in browser.call_args_list))
                browser.side_effect = RuntimeError('login failed')
                with self.assertRaisesRegex(RuntimeError, 'login failed'):
                    zitadel.check_grant_change(api, None, fixture, tenant)
                self.assertEqual(grant['roleKeys'], [tenant + '-admins'])
                grant['projectId'] = fixture['machine_project_id']
                with self.assertRaisesRegex(RuntimeError, 'grant owner'):
                    zitadel.check_grant_change(api, None, fixture, tenant)
                self.assertEqual(len(changes), 4)

    def test_password_only_policy_is_configured_before_creating_users(self):
        api = FakeAPI()
        zitadel.provision(api)
        self.assertEqual(api.calls[0][:2], ('GET', '/admin/v1/policies/login'))
        self.assertEqual([call[0] for call in api.calls[1:4]], ['DELETE'] * 3)
        self.assertTrue(all(call[1].startswith('/admin/v1/policies/login/') for call in api.calls[1:4]))
        api = FakeAPI()
        with patch.object(api, 'call', return_value={'policy': {'allowUsernamePassword': True, 'forceMfa': True}}) as call:
            with self.assertRaises(RuntimeError):
                zitadel.configure_password_only_fixture(api)
            self.assertEqual(call.call_count, 1)
        self.assertEqual(zitadel.ISSUER, 'http://zitadel.obco-lab-zitadel.svc:8080')

    def test_action_flattens_only_owned_project_and_known_roles(self):
        script = zitadel.action_script('owned', 'client')
        fixture = {'v1': {'user': {'grants': {'grants': [
            {'projectId': 'owned', 'roles': ['alpha-reads', 'alpha-reads', 'administrator']},
            {'projectId': 'foreign', 'roles': ['root-admins']}]}}}}
        code = script + '\nconst ctx=' + json.dumps(fixture) + ''';
ctx.v1.application={getClientId:()=>process.argv[1]};
let value=null;obcoGroups(ctx,{v1:{claims:{setClaim:(name,v)=>value=v}}});
process.stdout.write(JSON.stringify(value));'''
        for client, expected in [('client', ['alpha-reads']), ('other', None)]:
            result = subprocess.run(['node', '-e', code, client], text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), expected)

    def test_random_secrets_are_not_in_configmap_or_workload_literals(self):
        values = {'masterkey': 'a' * 32, 'database': 'test-private-value'}
        resources = zitadel.resources(values)
        for obj in resources:
            if obj['kind'] != 'Secret':
                self.assertNotIn(values['database'], json.dumps(obj))
        self.assertTrue(all(obj['metadata'].get('namespace') in (None, zitadel.NAMESPACE) for obj in resources))

    def test_password_complexity_and_uniqueness(self):
        values = {zitadel.password() for _ in range(20)}
        self.assertEqual(len(values), 20)
        self.assertTrue(all(len(v) == 36 for v in values))

    def test_loopback_api_disables_environment_proxy(self):
        with patch.object(zitadel.urllib.request, 'build_opener') as build:
            api = zitadel.API(12345, 'fake-bootstrap-token\n')
            self.assertEqual(api.token, 'fake-bootstrap-token')
            self.assertEqual(build.call_args.args[0].proxies, {})

    @patch.object(zitadel.time, 'sleep')
    def test_readiness_retries_only_transient_reads(self, sleep):
        api = zitadel.API(12345, 'fixture')
        path = '/admin/v1/policies/login'

        def error(code):
            return zitadel.urllib.error.HTTPError('', code, 'private message', {}, io.BytesIO(b'private body'))

        with patch.object(api.opener, 'open', side_effect=[
                error(503), TimeoutError(), error(502), io.BytesIO(b'{"policy":{"allowUsernamePassword":true}}')]) as send:
            self.assertTrue(api.call('GET', path)['policy']['allowUsernamePassword'])
            self.assertEqual(send.call_count, 4)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4])

        for method, code in [('GET', 401), ('GET', 403), ('POST', 503), ('PUT', 503), ('DELETE', 503)]:
            sleep.reset_mock()
            with patch.object(api.opener, 'open', side_effect=error(code)) as send:
                with self.assertRaisesRegex(RuntimeError, f'HTTP {code}') as caught:
                    api.call(method, path)
                self.assertNotIn('private', str(caught.exception))
                self.assertEqual(send.call_count, 1)
                sleep.assert_not_called()

    @patch.object(zitadel.time, 'sleep')
    def test_readiness_stops_after_bounded_attempts(self, sleep):
        api = zitadel.API(12345, 'fixture')
        with patch.object(api.opener, 'open', side_effect=TimeoutError()) as send:
            with self.assertRaisesRegex(RuntimeError, 'response omitted'):
                api.call('GET', '/admin/v1/policies/login')
            self.assertEqual(send.call_count, 7)
            self.assertEqual(sleep.call_count, 6)

    def test_machine_exchange_uses_basic_and_checks_subject(self):
        machine = {'namespace': 'root', 'role': 'read', 'client_id': 'machine',
                   'client_secret': 'fake', 'subject': 'service-user'}
        current = {'machine_users': [machine], 'machine_project_id': 'machine-project',
                   'users': [{'subject': 'human-user'}]}
        def encoded(subject):
            body = base64.urlsafe_b64encode(json.dumps({'sub': subject}).encode()).rstrip(b'=').decode()
            return json.dumps({'access_token': 'header.' + body + '.signature'}).encode()
        with patch.object(zitadel.urllib.request, 'build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(encoded('service-user'))
            self.assertEqual(len(zitadel.machine_tokens(current, 12345)), 1)
            self.assertEqual(build.call_args.args[0].proxies, {})
            request = build.return_value.open.call_args.args[0]
            self.assertIn(b'projects%3Aroles', request.data)
            self.assertNotIn(b'client_id', request.data)
            self.assertNotIn(b'client_secret', request.data)
            self.assertTrue(request.headers['Authorization'].startswith('Basic '))
            build.return_value.open.return_value = io.BytesIO(encoded('human-user'))
            with self.assertRaises(RuntimeError):
                zitadel.machine_tokens(current, 12345)

    def test_redirect_refuses_forwarding(self):
        with self.assertRaises(RuntimeError):
            zitadel.NoRedirect().redirect_request(None, None, 302, None, None, 'https://other.test')


if __name__ == '__main__':
    unittest.main()
