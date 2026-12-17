"""Regression cases for the integration lab matrix."""
from importlib import import_module
import unittest
from unittest.mock import patch

lab = import_module("lab-profiles")


class Profiles(unittest.TestCase):
    def test_isolated_changes(self):
        for path, profile in (
            ("hack/lab/authentik/values.yaml", "authentik"),
            ("examples/apps/transit/main.go", "transit"),
            ("hack/lab/pki-up.sh", "pki"),
            ("examples/kind/pki/simple/issuer.yaml", "pki"),
            ("examples/kind/ldap/oidc/groups.yaml", "ldap"),
            ("hack/lab/federation/test.sh", "ldap"),
            ("examples/recipes/generated-credentials/credentials.yaml", "eso"),
            ("hack/lab/identity-browser.sh", "identity"),
            ("hack/lab/groups/exercise.py", "groups"),
            ("examples/kind/ownership/password.yaml", "ownership"),
            ("internal/controller/sys/passwordpolicy.go", "ownership"),
            ("hack/lab/zitadel.py", "zitadel"),
            ("hack/lab/databases/mariadb.yaml", "db-mariadb"),
            ("hack/lab/databases/cassandra.py", "db-cassandra"),
            ("hack/lab/databases/influxdb.py", "db-influxdb"),
            ("hack/lab/databases/postgresql_lifecycle.py", "db-postgresql"),
        ):
            with self.subTest(path=path):
                self.assertEqual(lab.affected([path]), [profile])

    def test_chainsaw_suites(self):
        for suite, expected in {
            "database": lab.DATABASES,
            "provider": ["authentik", "zitadel"],
            "saas": [],
            "hsm": [],
            "nethsm": [],
            "unknown": lab.DEFAULT,
            **{name: [name] for name in ("identity", "eso", "pki", "transit", "ldap", "freeipa",
                                         "groups", "rabbitmq", "ownership", "audit")},
        }.items():
            with self.subTest(suite=suite):
                self.assertEqual(lab.affected([f"test/lab/{suite}/chainsaw-test.yaml"]), expected)
        for path in ("test/lab/bootstrap.yaml", "test/lab/ready.yaml", "hack/lab/chainsaw.sh",
                     "hack/lab/bin/lab-exec", "hack/e2e/check-kind.sh", "hack/e2e/check-report.py",
                     "test/kind/.chainsaw.yaml"):
            with self.subTest(path=path):
                self.assertEqual(lab.affected([path]), lab.DEFAULT)
        self.assertEqual(lab.affected(["test/chainsaw/demo/chainsaw-test.yaml"]), ["applications"])

    def test_directory_dependencies(self):
        self.assertEqual(lab.affected(["hack/lab/plugins/build-image.sh"]), ["applications", "ldap", "freeipa"])
        for path in ("examples/kind/combined/transit/workload.yaml",
                     "api/auth/v1alpha1/ldapauthuser_types.go", "hack/lab/combined/tenant_transit.py"):
            self.assertEqual(lab.affected([path]), ["ldap", "freeipa"])
        for path in ("internal/controller/sys/aclpolicy.go", "config/crd/bases/sys.obco.dev_aclpolicies.yaml"):
            self.assertEqual(lab.affected([path]), ["applications", "ldap", "groups", "freeipa"])
        for path in ("internal/controller/secrets/pkikey.go", "config/crd/bases/secrets.obco.dev_pkiroles.yaml"):
            self.assertEqual(lab.affected([path]), ["ldap", "freeipa", "pki"])
        self.assertEqual(lab.affected(["api/secrets/v1alpha1/transitkey_types.go"]), ["ldap", "freeipa", "transit"])
        self.assertEqual(lab.affected(["examples/kind/freeipa/auth.yaml"]), ["freeipa"])
        self.assertEqual(lab.affected(["internal/controller/sys/audit.go"]), ["audit"])

    def test_offline_tests_do_not_launch_clusters(self):
        paths = ["hack/ci/lab-profiles-test.py", "hack/lab/test_kubectl.py"]
        self.assertEqual(lab.affected(paths), [])
        self.assertEqual(lab.affected(paths + ["hack/lab/rabbitmq/run.sh"]), ["rabbitmq"])

    def test_shared_resources_run_root_and_child_scenarios(self):
        for path in ("internal/controller/sys/authmount.go", "api/sys/v1alpha1/secretsmount_types.go",
                     "config/crd/bases/sys.obco.dev_baonamespaces.yaml", "api/core/v1alpha1/baoconnection_types.go",
                     "config/crd/bases/core.obco.dev_baoservers.yaml", "internal/controller/core/connection_controller.go",
                     "internal/controller/core/server_controller.go"):
            with self.subTest(path=path):
                self.assertEqual(lab.affected([path]), ["applications"])

    def test_workload_authentication(self):
        for path in ("api/auth/v1alpha1/kubernetesauthrole_types.go",
                     "internal/controller/auth/kubernetesauthconfig.go",
                     "config/crd/bases/auth.obco.dev_kubernetesauthroles.yaml"):
            self.assertEqual(lab.affected([path]), ["applications", "rabbitmq", "transit", "eso", "pki"])

    def test_chart_verification(self):
        for path in ("hack/lab/charts.sha256", "hack/lab/install-chart.sh"):
            self.assertEqual(lab.affected([path]), ["authentik", "eso", "pki"])

    def test_postgres_update(self):
        paths = ["hack/e2e/postgres.yaml", "hack/lab/authentik.py",
                 "hack/lab/zitadel.py", "hack/lab/databases/postgresql.yaml"]
        self.assertEqual(lab.affected(paths), ["authentik", "zitadel", "db-postgresql"])

    def test_database_helpers(self):
        self.assertEqual(lab.affected(["hack/lab/databases/provider_utils.py"]), ["applications"] + lab.DATABASES)
        self.assertEqual(lab.affected(["hack/lab/databases/sql_common.py"]),
                         ["db-postgresql", "db-mysql", "db-mariadb"])

    def test_shared_and_unknown(self):
        for path in ("hack/lab/up.sh", "hack/lab/databases/new.py",
                     "hack/lab/authentik.py\nother"):
            self.assertEqual(lab.affected(["hack/lab/zitadel.py", path]), lab.DEFAULT)
        self.assertEqual(lab.affected([]), lab.DEFAULT)

    def test_scope(self):
        self.assertEqual(lab.affected(["internal/engine/reconcile.go", "go.mod", "hack/e2e/postgres.yaml"]), ["ownership"])
        self.assertEqual(lab.affected(["hack/lab/identity-up.sh"]), ["identity"])
        self.assertEqual(lab.affected(["hack/lab/saas/operator_lab.py"]), ["applications"] + lab.IDENTITY + ["eso"])
        self.assertEqual(lab.affected(["hack/lab/keycloak.yaml", "README.md"]), ["identity", "ldap", "groups"])
        self.assertEqual(lab.affected(["hack/lab/saas/jwt_lab.py"]), ["authentik", "zitadel"])
        self.assertEqual(lab.affected(["hack/lab/saas/okta.py", "hack/lab/hsm/run.sh", "hack/lab/eso.py"]), ["eso"])
        self.assertEqual(lab.affected(["internal/controller/auth/jwtauthconfig.go"]), lab.IDENTITY)
        self.assertEqual(lab.affected(["hack/lab/pki.py", "hack/lab/plugins/up.sh"]), ["ldap", "freeipa", "pki"])

    def test_advanced_lab_selection(self):
        for path, expected in (
            ("hack/lab/combined/tenant_transit.py", ["ldap", "freeipa"]),
            ("hack/lab/pki/scenarios.py", ["pki"]),
            ("examples/kind/groups/membership.yaml", ["groups"]),
            ("hack/lab/rabbitmq/run.sh", ["rabbitmq"]),
            ("examples/kind/rabbitmq/role.yaml", ["rabbitmq"]),
            ("internal/controller/secrets/rabbitmqrole.go", ["rabbitmq"]),
            ("config/crd/bases/secrets.obco.dev_rabbitmqconfigs.yaml", ["rabbitmq"]),
            ("hack/lab/ownership/exercise.py", ["ownership"]),
            ("config/crd/bases/identity.obco.dev_identitygroupmemberships.yaml", lab.IDENTITY + ["freeipa"]),
            ("config/crd/bases/sys.obco.dev_passwordpolicies.yaml", ["ownership"]),
        ):
            with self.subTest(path=path):
                self.assertEqual(lab.affected([path]), expected)
                for profile in expected:
                    self.assertEqual(lab.profiles("workflow_dispatch", profile), [profile])

    def test_merge_diff(self):
        for changed, expected in (
            (b"README.md\0", []),
            (b"hack/ci/kind-mirror.sh\0", ["applications"]),
            (b"hack/ci/docker-mirror.sh\0", ["applications"]),
            (b"docs/file.md\0" * 301 + b"hack/lab/freeipa/server.py\0", ["freeipa"]),
            (b"Makefile\0", []),
        ):
            with self.subTest(changed=changed[:40]), patch.object(lab.subprocess, "check_output",
                    side_effect=[changed, b"+SYFT_VERSION ?= v1.2.3"]) as diff:
                self.assertEqual(lab.profiles("pull_request", ""), expected)
                self.assertIn("--no-renames", diff.call_args_list[0].args[0])

    def test_tool_inventory(self):
        for pin, expected in (("KIND_NODE_IMAGE", lab.DEFAULT), ("KIND_VERSION", lab.DEFAULT),
                              ("CHAINSAW_VERSION", lab.DEFAULT), ("SYFT_VERSION", []), ("GRYPE_SHA256_linux_amd64", [])):
            with self.subTest(pin=pin), patch.object(lab.subprocess, "check_output",
                    side_effect=[b"inventory/tools.mk\0", f"+{pin} ?= update".encode()]):
                self.assertEqual(lab.profiles("pull_request", ""), expected)

    def test_schedule_and_dispatch(self):
        self.assertEqual(len(lab.DEFAULT), 19)
        self.assertIn("applications", lab.affected(["internal/controller/identity/identityentity.go"]))
        for path in ("gitops/flux/bootstrap/source.yaml", "config/crd/bases/identity.obco.dev_oidcproviders.yaml",
                     "gitops/scenarios/approle/root.yaml", "hack/lab/scenarios/run.py", "api/auth/v1alpha1/certauthrole_types.go"):
            self.assertEqual(lab.affected([path]), ["applications"])
        self.assertEqual(lab.profiles("schedule", ""), lab.DEFAULT)
        self.assertEqual(lab.profiles("workflow_dispatch", "all"), lab.DEFAULT)
        self.assertEqual(lab.profiles("workflow_dispatch", "ldap"), ["ldap"])
        with self.assertRaises(ValueError):
            lab.profiles("workflow_dispatch", "unknown")


if __name__ == "__main__":
    unittest.main()
