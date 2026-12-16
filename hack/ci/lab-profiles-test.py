"""Regression cases for the integration lab matrix."""
from importlib import import_module
import unittest

lab = import_module("lab-profiles")


class Profiles(unittest.TestCase):
    def test_isolated_changes(self):
        for path, profile in (
            ("hack/lab/authentik/values.yaml", "authentik"),
            ("examples/apps/transit/main.go", "transit"),
            ("api/secrets/v1alpha1/transitkey_types.go", "transit"),
            ("internal/controller/secrets/pkikey.go", "pki"),
            ("hack/lab/pki-up.sh", "pki"),
            ("hack/lab/plugins/build-image.sh", "ldap"),
            ("api/auth/v1alpha1/ldapauthuser_types.go", "ldap"),
            ("examples/recipes/generated-credentials/credentials.yaml", "eso"),
            ("hack/lab/identity-browser.sh", "identity"),
            ("hack/lab/zitadel.py", "zitadel"),
            ("hack/lab/databases/mariadb.yaml", "db-mariadb"),
            ("hack/lab/databases/cassandra.py", "db-cassandra"),
            ("hack/lab/databases/influxdb.py", "db-influxdb"),
            ("hack/lab/databases/postgresql_lifecycle.py", "db-postgresql"),
        ):
            with self.subTest(path=path):
                self.assertEqual(lab.affected([path]), [profile])

    def test_chart_verification(self):
        for path in ("hack/lab/charts.sha256", "hack/lab/install-chart.sh"):
            self.assertEqual(lab.affected([path]), ["authentik", "eso", "pki"])

    def test_postgres_update(self):
        paths = ["hack/e2e/postgres.yaml", "hack/lab/authentik.py",
                 "hack/lab/zitadel.py", "hack/lab/databases/postgresql.yaml"]
        self.assertEqual(lab.affected(paths), ["authentik", "zitadel", "db-postgresql"])

    def test_database_helpers(self):
        self.assertEqual(lab.affected(["hack/lab/databases/provider_utils.py"]), lab.DATABASES)
        self.assertEqual(lab.affected(["hack/lab/databases/sql_common.py"]),
                         ["db-postgresql", "db-mysql", "db-mariadb"])

    def test_shared_and_unknown(self):
        for path in ("hack/lab/up.sh", "hack/lab/databases/new.py",
                     "hack/lab/authentik.py\nother"):
            self.assertEqual(lab.affected(["hack/lab/zitadel.py", path]), lab.DEFAULT)
        self.assertEqual(lab.affected([]), lab.DEFAULT)

    def test_scope(self):
        self.assertEqual(lab.affected(["internal/engine/reconcile.go", "go.mod", "hack/e2e/postgres.yaml"]), [])
        self.assertEqual(lab.affected(["hack/lab/keycloak.yaml", "README.md"]), ["identity", "eso"])
        self.assertEqual(lab.affected(["hack/lab/provider-test.sh"]), ["authentik", "zitadel"])
        self.assertEqual(lab.affected(["hack/lab/saas/okta.py", "hack/lab/hsm/run.sh", "hack/lab/eso.py"]), ["eso"])
        self.assertEqual(lab.affected(["internal/controller/auth/jwtauthconfig.go"]), lab.IDENTITY)
        self.assertEqual(lab.affected(["hack/lab/pki.py", "hack/lab/plugins/up.sh"]), ["pki", "ldap"])

    def test_schedule_and_dispatch(self):
        self.assertEqual(len(lab.DEFAULT), 13)
        self.assertEqual(lab.profiles("schedule", ""), lab.DEFAULT)
        self.assertEqual(lab.profiles("workflow_dispatch", "all"), lab.DEFAULT)
        self.assertEqual(lab.profiles("workflow_dispatch", "ldap"), ["ldap"])
        with self.assertRaises(ValueError):
            lab.profiles("workflow_dispatch", "unknown")


if __name__ == "__main__":
    unittest.main()
