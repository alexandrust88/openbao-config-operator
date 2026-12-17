"""Check the shared Flux boundary without a cluster."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch

import run


class FluxTests(TestCase):
    def test_exact_revision_and_current_conditions(self):
        h = Mock(revision='a' * 40)
        rev = 'sha1:' + h.revision

        def ready(**status):
            condition = dict(type='Ready', status='True', observedGeneration=2)
            return dict(metadata=dict(generation=2), status=dict(conditions=[condition], **status))

        source = ready(artifact=dict(revision=rev))
        app = ready(lastAppliedRevision=rev)

        def synced():
            h.get.side_effect = [source, app]
            return run.synced(h, 'lab-approle')

        self.assertTrue(synced())
        app['metadata']['generation'] += 1
        self.assertFalse(synced())
        app = ready(lastAppliedRevision='sha1:' + 'b' * 40)
        self.assertFalse(synced())
        source['status']['artifact']['revision'] = app['status']['lastAppliedRevision']
        self.assertFalse(synced())

    def test_diagnostics_omit_messages_and_report_missing_objects(self):
        app = run.common.load_yaml(run.CONFIG / 'flux.yaml')['items'][0]
        h = Mock()
        h.get.side_effect = [{'status': {'conditions': [
            {'reason': 'HealthCheckFailed', 'message': 'private response'},
            {'reason': 'unsafe\nannotation'}]}}, {}]
        output = StringIO()
        with redirect_stderr(output):
            run.report_conditions(h, app, run.rendered(app)[:1])
        self.assertIn('HealthCheckFailed', output.getvalue())
        self.assertIn('missing', output.getvalue())
        self.assertNotIn('private', output.getvalue())
        self.assertNotIn('unsafe', output.getvalue())

    def test_flux_mount_health_alone_cannot_pass_radius(self):
        apps = run.common.load_yaml(run.CONFIG / 'flux.yaml')['items']
        app = next(a for a in apps if a['metadata']['name'] == 'lab-radius')
        with patch.object(run, 'synced', return_value=True), patch.object(run, 'report_conditions'), \
                patch.object(run.identity, 'wait_ready', side_effect=RuntimeError('pending')) as wait:
            with self.assertRaisesRegex(RuntimeError, 'pending'):
                run.verify(Mock(revision='a' * 40), app)
        self.assertEqual(wait.call_args.args[0], run.rendered(app))

    def test_failures_preserve_other_probes_and_all_cleanups(self):
        apps = [app for app in run.common.load_yaml(run.CONFIG / 'flux.yaml')['items']
                if app['metadata']['name'] in ('lab-cert-auth', 'lab-radius-mounts', 'lab-radius')]
        events = []
        h = Mock(context='kind-openbao-config-operator-lab', revision='a' * 40)
        output = StringIO()
        with patch.dict(run.os.environ, KUBECONFIG='fixture'), patch.object(run.common, 'Harness', return_value=h), \
                patch.object(run.common, 'load_yaml', side_effect=[{}, {'items': apps}]), \
                patch.object(run, 'flux'), patch.object(run, 'cert_auth') as cert, patch.object(run, 'radius') as radius, \
                patch.object(run, 'verify') as verify, patch.object(run.subprocess, 'run') as chainsaw, redirect_stderr(output):
            h.apply.side_effect = lambda app: events.append('apply ' + app['metadata']['name']) if app in apps else None
            verify.side_effect = lambda _, app: events.append('verify ' + app['metadata']['name'])
            radius.prepare.side_effect = lambda: events.append('prepare')
            radius.test.side_effect = lambda: events.append('probe')
            cert.prepare.side_effect = RuntimeError('private setup data')
            radius.cleanup.side_effect = RuntimeError('private cleanup data')
            chainsaw.side_effect = run.subprocess.CalledProcessError(1, 'chainsaw')
            with redirect_stdout(output), self.assertRaisesRegex(SystemExit, 'lab-cert-auth, chainsaw, lab-radius'):
                run.main()
        cert.test.assert_not_called()
        self.assertEqual(events, ['prepare', 'apply lab-radius-mounts', 'apply lab-radius',
                                  'verify lab-radius-mounts', 'verify lab-radius', 'probe'])
        radius.cleanup.assert_called_once()
        cert.cleanup.assert_called_once()
        self.assertIn('lab-radius-mounts cleanup failed', output.getvalue())
        self.assertNotIn('private', output.getvalue())

    def test_failed_radius_setup_blocks_dependent_apply(self):
        apps = [app for app in run.common.load_yaml(run.CONFIG / 'flux.yaml')['items']
                if app['metadata']['name'].startswith('lab-radius')]
        h = Mock(context='kind-openbao-config-operator-lab')
        with patch.dict(run.os.environ, KUBECONFIG='fixture'), patch.object(run.common, 'Harness', return_value=h), \
                patch.object(run.common, 'load_yaml', side_effect=[{}, {'items': apps}]), \
                patch.object(run, 'flux'), patch.object(run, 'radius') as radius, \
                patch.object(run.subprocess, 'run'), redirect_stderr(StringIO()):
            radius.prepare.side_effect = RuntimeError()
            with self.assertRaisesRegex(SystemExit, 'lab-radius-mounts, lab-radius'):
                run.main()
        self.assertFalse(any(call.args[0] in apps for call in h.apply.call_args_list))
        radius.cleanup.assert_called_once()

    def test_scoped_permissions_and_distinct_objects(self):
        apps = run.common.load_yaml(run.CONFIG / 'flux.yaml')['items']
        account, role, binding = run.common.load_yaml(run.CONFIG / 'rbac.yaml')['items']
        self.assertEqual(role['kind'], 'Role')
        self.assertEqual(role['metadata']['namespace'], 'obco-lab')
        self.assertEqual(binding['subjects'], [dict(kind='ServiceAccount', **account['metadata'])])
        granted = {(group, resource) for rule in role['rules']
                   for group in rule['apiGroups'] for resource in rule['resources']}
        resources = {}
        for group, plural in granted:
            crd = run.common.load_yaml(run.ROOT / 'config/crd/bases' / f'{group}_{plural}.yaml')
            resources[group, crd['spec']['names']['kind']] = plural
        required, objects = set(), set()
        self.assertCountEqual([app['spec']['path'] for app in apps],
                              ['./gitops/scenarios/' + p.parent.name
                               for p in run.CONFIG.glob('*/kustomization.yaml')])
        for app in apps:
            spec = app['spec']
            self.assertEqual(spec['serviceAccountName'], account['metadata']['name'])
            self.assertEqual(spec['sourceRef']['name'], run.flux.SOURCE)
            self.assertTrue(spec['prune'])
            self.assertTrue(spec['wait'])
            if app['metadata']['name'] == 'lab-radius':
                self.assertEqual(spec['dependsOn'], [{'name': 'lab-radius-mounts'}])
            self.assertEqual(spec['targetNamespace'], 'obco-lab')
            for obj in run.rendered(app):
                group = obj['apiVersion'].split('/')[0]
                self.assertTrue(group.endswith('.obco.dev'))
                self.assertEqual(obj['metadata']['namespace'], 'obco-lab')
                key = (group, obj['kind'], obj['metadata']['name'])
                self.assertNotIn(key, objects)
                objects.add(key)
                required.add((group, resources[group, obj['kind']]))
        self.assertEqual(granted, required)
