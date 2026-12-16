"""Check the shared Flux boundary without a cluster."""
from unittest import TestCase
from unittest.mock import Mock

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
            self.assertTrue(spec['prune'] and spec['wait'])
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
