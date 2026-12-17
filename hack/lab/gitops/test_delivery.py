"""GitOps checks bind the public Git SHA and require successful Chainsaw execution."""
import os
import unittest
from unittest.mock import Mock, patch

import argocd
import common
import flux


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.h = Mock(context='kind-fixture', revision='a' * 40)
        self.artifact = 'main@sha1:' + self.h.revision
        self.h.get.return_value = {'status': {'artifact': {'revision': self.artifact}}}

    def test_delivery_checks(self):
        for provider in (argocd, flux):
            with self.subTest(provider=provider.__name__), patch.dict(os.environ, {'RUNNER_TEMP': '/reports'}), \
                    patch.object(common, 'policy', return_value='original'), patch.object(common.subprocess, 'run') as run:
                run.return_value.returncode = 0
                common.check_delivery(self.h, provider, 'modified')
                self.assertEqual(run.call_args.args[0], ['hack/e2e/check-kind.sh',
                                 'test/gitops-kind/' + provider.__name__, '/reports', self.h.context, 'gitops'])
                env = run.call_args.kwargs['env']
                self.assertEqual(env['GITOPS_REVISION'], self.h.revision)
                self.assertEqual(env['GITOPS_POLICY'], 'original')
                self.assertEqual(env['GITOPS_DRIFT'], 'modified')
                if provider is flux:
                    self.assertEqual(env['GITOPS_ARTIFACT'], self.artifact)
                run.return_value.returncode = 1
                with self.assertRaisesRegex(RuntimeError, 'Chainsaw'):
                    common.check_delivery(self.h, provider, 'modified')

    def test_stale_flux_source_and_noop_drift_fail_before_patching(self):
        self.h.revision = 'b' * 40
        with patch.object(common, 'policy', return_value='original'), patch.object(common.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'artifact'):
                common.check_delivery(self.h, flux, 'modified')
            with self.assertRaisesRegex(ValueError, 'distinct drift'):
                common.check_delivery(self.h, argocd, 'original')
            run.assert_not_called()
