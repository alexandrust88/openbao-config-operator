import unittest
from unittest.mock import Mock, patch

import exercise


class TenantTests(unittest.TestCase):
    def test_scoped_login_and_foreign_key_matrix(self):
        users = {t + "-" + role: None for t in exercise.identity.TENANTS for role in ("admin", "developer")}
        bao = Mock()
        bao.request.return_value = (403, {})
        with patch.object(exercise.verify, "login") as login, patch.object(exercise, "personal_paths") as paths, \
                patch.object(exercise, "tenant_pki") as pki, patch.object(exercise, "tenant_transit") as transit:
            login.return_value.__enter__.return_value = (object(), set())
            paths.return_value = ["a", "b"]
            transit.exercise.side_effect = lambda _, tenant, *_args: tenant
            exercise.exercise(bao, users)
            self.assertEqual(pki.issue.call_count, 3)
            self.assertEqual(bao.request.call_count, 21)
            self.assertEqual({(c.args[1], c.args[3]) for c in transit.verify_isolation.call_args_list},
                             {(a, b) for a in exercise.identity.TENANTS for b in exercise.identity.TENANTS if a != b})
            bao.request.return_value = (200, {})
            with self.assertRaises(RuntimeError):
                exercise.exercise(bao, users)
