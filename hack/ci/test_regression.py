import unittest

from regression import CHECKS, CORE, RELEASE, plan, select, pin_jobs


class Regression(unittest.TestCase):
    def test_isolated_changes(self):
        for path, expected in {
            "hack/lab/plugins/chart/values.yaml": {"lint", "docs-examples", "manifests"},
            "examples/kind/ldap/simple/config.yaml": {"lint", "docs-examples"},
            "hack/lab/databases/mariadb.yaml": {"lint", "docs-examples"},
            "hack/lab/authentik/values.yaml": {"lint", "docs-examples"},
            ".github/workflows/helm.yml": CHECKS | {"manifests"},
            "gitops/flux/operator/source.yaml": {"lint", "docs-examples", "manifests"},
            "hack/ci/lab-profiles-test.py": {"lint", "actionlint"},
            "hack/lab/test_kubectl.py": {"lint", "actionlint"},
            "hack/ci/local-image.sh": CHECKS | {"manifests", "e2e"},
            "docs/guides/argocd.md": {"docs-examples", "actionlint", "lint"},
            "docs/guides/flux.md": {"docs-examples", "actionlint", "lint"},
            "docs/guide.md": {"docs-examples", "actionlint"},
            "renovate.json": CHECKS,
            "inventory/quality.pins": CHECKS | {"manifests"},
            "inventory/releases.json": CHECKS,
            ".github/actions/setup-go/action.yml": CHECKS | {"test", "lint"},
            "test/integration/example.go": {"lint", "integration-shard"},
        }.items():
            with self.subTest(path=path):
                self.assertEqual(select([path]), expected)

    def test_combined_postgres_update(self):
        jobs = select(["hack/e2e/postgres.yaml", "hack/lab/authentik.py",
                       "hack/lab/databases/postgresql.yaml", "hack/lab/zitadel.py"])
        self.assertIn("e2e", jobs)
        self.assertFalse({"integration-shard", "namespaces", "livekit"} & jobs)

    def test_no_bypass(self):
        self.assertEqual(select([]), CORE | CHECKS)
        for path in ["unknown", "go.mod", "go.sum", "internal/refs/refs.go", "Makefile",
                     ".github/workflows/ci.yml", "hack/ci/regression.py", "x\ndocs/example.md"]:
            self.assertTrue(CORE <= select(["renovate.json", path]))

    def test_framework_only(self):
        diff = "-\tgithub.com/onsi/gomega v1.38.1\n+\tgithub.com/onsi/gomega v1.38.2"
        self.assertTrue(pin_jobs(diff))
        for extra in ("+go 1.27", "+golang.org/x/net v0.64.0", "+replace bad", "-toolchain go1.26.12"):
            self.assertFalse(pin_jobs(diff + "\n" + extra))
        self.assertFalse(pin_jobs(""))

    def test_build_tool_pins(self):
        diff = "-SYFT_VERSION ?= v1.57.1\n+SYFT_VERSION ?= v1.57.2"
        self.assertEqual(pin_jobs(diff), CHECKS | {"syft"})
        self.assertEqual(pin_jobs(diff.replace("SYFT", "OCM")), CHECKS | {"ocm"})
        self.assertEqual(pin_jobs(diff.replace("SYFT", "HELM")), CHECKS | {"manifests"})
        self.assertIsNone(pin_jobs(diff + "\n+test: build"))
        self.assertIsNone(pin_jobs(diff.replace("SYFT", "BAO")))

    def test_event_profiles(self):
        main = "refs/heads/main"
        self.assertTrue(CORE <= plan("push", main, ["README.md"]))
        self.assertEqual(plan("push", "refs/tags/v1.2.3", []), RELEASE)
        self.assertEqual(plan("workflow_dispatch", main, []), RELEASE)
        self.assertIn("livekit", plan("schedule", main, []))
        self.assertNotIn("integration-shard", plan("schedule", main, []))
