"""Check the shared Flux boundary without a cluster."""
from contextlib import redirect_stderr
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
            if app['metadata']['name'] == 'lab-radius':
                self.assertFalse(spec.get('wait'))
                self.assertCountEqual(spec['healthChecks'], [
                    dict(apiVersion=o['apiVersion'], kind=o['kind'], name=o['metadata']['name'],
                         namespace=o['metadata']['namespace'])
                    for o in run.rendered(app) if o['kind'] == 'AuthMount'])
            else:
                self.assertTrue(spec['wait'])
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
