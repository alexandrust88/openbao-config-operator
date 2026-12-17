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
            "hack/ci/prepare-kind.sh": CHECKS | {"manifests", "e2e"},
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

    def test_chainsaw(self):
        for path in ('test/kind/core/chainsaw-test.yaml', 'test/docs-kind/run.sh', 'hack/e2e/run.sh'):
            self.assertIn('e2e', select([path]))
        for suite in ("test/lab/pki", "test/chainsaw/approle", "test/gitops-kind/flux"):
            self.assertEqual(select([suite + "/chainsaw-test.yaml"]), {"lint", "docs-examples"})
        self.assertEqual(select(["test/lab/saas/chainsaw-test.yaml"]), {"lint", "saas-browser-harness"})
        self.assertEqual(select(["test/admission-kind/check.sh"]), CHECKS | {"manifests"})
        for suite in ("test/helm-kind/smoke", "test/admission-kind"):
            self.assertIn("lint", select([suite + "/chainsaw-test.yaml"]))
        for path in ("hack/e2e/check-kind.sh", "hack/e2e/check-report.py", "test/kind/.chainsaw.yaml"):
            self.assertTrue({"e2e", "manifests"} <= select([path]))
        self.assertEqual(pin_jobs("+CHAINSAW_VERSION ?= v0.2.15"), CHECKS | {"lint", "e2e", "manifests"})
        self.assertIsNone(pin_jobs(""))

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
