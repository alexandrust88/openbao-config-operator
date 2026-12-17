import unittest
from unittest.mock import patch

import ha


class Routing(unittest.TestCase):
    def setUp(self):
        self.pods = [
            {'metadata': {'name': f'bao-{i}', 'labels': {'openbao-active': str(i == 0).lower()}},
             'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}} for i in range(3)
        ]
        self.endpoint = {'conditions': {'ready': True}, 'targetRef': {'kind': 'Pod', 'name': 'bao-0'}}

    def test_only_active_endpoint(self):
        self.assertEqual(ha.routed_leader(self.pods, [self.endpoint]), 'bao-0')
        self.assertIsNone(ha.routed_leader(self.pods[:2], [self.endpoint]))
        self.assertIsNone(ha.routed_leader(self.pods, []))
        for bad in [
            {'targetRef': {'name': 'bao-1', 'kind': 'Pod'}}, {'targetRef': {}},
            {'conditions': {'ready': False}}, {'conditions': {'ready': True, 'terminating': True}},
        ]:
            with self.subTest(bad=bad):
                self.assertIsNone(ha.routed_leader(self.pods, [self.endpoint | bad]))

    def test_all_replicas_ready_with_one_leader(self):
        for index, key, change in [
            (0, 'metadata', {'deletionTimestamp': 'now'}),
            (1, 'status', {'conditions': []}),
            (1, 'metadata', {'labels': {'openbao-active': 'true'}}),
            (0, 'metadata', {'labels': {}}),
        ]:
            with self.subTest(change=change), patch.dict(self.pods[index][key], change):
                self.assertIsNone(ha.routed_leader(self.pods, [self.endpoint]))

    def test_require_replacement_before_reporting_recovery(self):
        for index, pod in enumerate(self.pods):
            pod['metadata']['uid'] = str(index)
        with patch.object(ha, 'get', side_effect=lambda _, kind, *args: {
            'pods': {'items': self.pods}, 'endpointslices': {'items': [{'endpoints': [self.endpoint]}]}
        }[kind]), patch.object(ha, 'output', side_effect=['true', 'false', 'false']):
            self.assertIsNone(ha.topology('1'))
            self.pods[1]['metadata']['uid'] = 'replacement'
            self.assertEqual(ha.topology('1'), 'bao-0')
