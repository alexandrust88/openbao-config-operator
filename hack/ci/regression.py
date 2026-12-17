"""Choose jobs from the merge diff. Missing evidence always expands the run."""
import json
import os
import re
import subprocess
import sys

CHECKS = {"actionlint", "zizmor", "pinact", "poutine", "renovate-config"}
CORE = {"lint", "test", "integration-shard", "govulncheck", "verify-generated",
        "api-coverage", "namespaces", "livekit", "e2e", "docs-examples", "manifests",
        "saas-browser-harness"}
RELEASE = CORE - {"namespaces", "livekit", "saas-browser-harness"}
NIGHTLY = {"test", "namespaces", "livekit", "e2e", "saas-browser-harness"}


def affected(path):
    if path in {".github/workflows/ci.yml", ".github/workflows/regression-scope.yml"}:
        return CORE | CHECKS
    if path == "inventory/releases.json":
        return CHECKS
    if path in {".github/workflows/helm.yml", "inventory/quality.pins", "hack/ci/quality-pins.sh"}:
        return CHECKS | {"manifests"}
    if path == "gitops/flux/operator/source.yaml":
        return {"lint", "docs-examples", "manifests"}
    if path in {"hack/ci/local-image.sh", "hack/ci/prepare-kind.sh"}:
        return CHECKS | {"manifests", "e2e"}
    if path == ".github/workflows/e2e.yml":
        return CHECKS | {"e2e"}
    if path == ".github/actions/setup-go/action.yml":
        return CHECKS | {"lint", "test"}
    if path.startswith(".github/actions/browser-deps/"):
        return CHECKS | {"saas-browser-harness"}
    if path.startswith((".github/workflows/", ".github/actions/")):
        return CHECKS
    if path in {"renovate.json", ".github/dependabot.yml"}:
        return CHECKS
    if path in {"hack/ci/lab-profiles.py", "hack/ci/lab-profiles-test.py", "hack/lab/test_kubectl.py"}:
        return {"lint", "actionlint"}
    if path.startswith(("hack/ci/", "hack/github/", "test/dependencies/")):
        return CORE | CHECKS
    if path.startswith(("hack/lab/browser/", "hack/lab/saas/", "test/lab/saas/")):
        return {"lint", "saas-browser-harness"}
    if path.startswith("hack/lab/plugins/chart/"):
        return {"lint", "docs-examples", "manifests"}
    if path.startswith(("hack/lab/", "gitops/", "examples/kind/",
                        "test/lab/", "test/gitops-kind/", "test/chainsaw/")):
        return {"lint", "docs-examples"}
    if path.startswith(("hack/chart/", "charts/", "config/rbac/", "test/helm-kind/")):
        return {"manifests", "verify-generated", "e2e", "actionlint"}
    if path.startswith(("hack/release/", "hack/ocm/", "test/admission-kind/")):
        return CHECKS | {"manifests"}
    if path in {"hack/e2e/check-kind.sh", "hack/e2e/check-report.py", "test/kind/.chainsaw.yaml"}:
        return {"lint", "actionlint", "e2e", "manifests"}
    if path.startswith(("test/kind/", "test/docs-kind/", "hack/e2e/")):
        return {"lint", "actionlint", "e2e"}
    if path.startswith(("test/livekit/", "examples/live/")):
        return {"lint", "livekit", "e2e", "actionlint"}
    if path.startswith("test/integration/"):
        return {"lint", "integration-shard"}
    if path in {"docs/guides/argocd.md", "docs/guides/argocd-cm-health.yaml", "docs/guides/flux.md"}:
        return {"docs-examples", "actionlint", "lint"}
    if path.startswith(("test/docs/", "docs/", "hack/docs/")) or path in {"README.md", "mkdocs.yml"}:
        return {"docs-examples", "actionlint"}
    if path in {"Dockerfile", ".dockerignore"}:
        return {"e2e", "manifests", "renovate-config"}
    if path in {"go.mod", "go.sum", "Makefile"}:
        return CORE | CHECKS
    if path.startswith(("api/", "internal/", "cmd/", "config/", "examples/", "examples-generated/")):
        return CORE
    return CORE | CHECKS


def select(paths):
    if not paths:
        return CORE | CHECKS
    selected = set().union(*(affected(path) for path in paths))
    if any(path.startswith(("test/helm-kind/", "test/admission-kind/")) and path.endswith(".yaml") for path in paths):
        selected.add("lint")
    return selected


def pin_jobs(diff):
    edits = [line[1:] for line in diff.splitlines()
             if line.startswith(("+", "-")) and not line.startswith(("+++ ", "--- "))]
    if not edits:
        return None
    for tool, repo, jobs in [
        ("CHAINSAW", "kyverno/chainsaw", {"lint", "e2e", "manifests"}),
        ("SYFT", "anchore/syft", {"syft"}),
        ("OCM", "open-component-model/ocm", {"ocm"}),
        ("HELM", "helm/helm", {"manifests"}),
        ("KUBECONFORM", "yannh/kubeconform", {"manifests"}),
    ]:
        pattern = (rf"({tool}_VERSION \?= |# renovate: datasource=github-release-attachments depName={repo} version=)"
                   rf"v[0-9]+\.[0-9]+\.[0-9]+|{tool}_SHA256_(linux|darwin)_(amd64|arm64) \?= [a-f0-9]{{64}}")
        if all(re.fullmatch(pattern, line) for line in edits):
            return CHECKS | jobs
    return None


def changed(base):
    parent = subprocess.run(["git", "rev-parse", "--verify", "HEAD^1"], capture_output=True)
    if not base or parent.returncode or parent.stdout.decode().strip() != base:
        return []
    raw = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", "HEAD^1", "HEAD"])
    paths = os.fsdecode(raw).split("\0")[:-1]
    return paths


def isolated_update(paths):
    if paths in (["Makefile"], ["inventory/tools.mk"]):
        diff = subprocess.check_output(["git", "diff", "-U0", "HEAD^1", "HEAD", "--", *paths])
        return pin_jobs(os.fsdecode(diff))
    return None


def plan(event, ref, paths):
    if event == "pull_request":
        return select(paths)
    if event == "schedule":
        return NIGHTLY | CHECKS
    if event == "workflow_dispatch" or ref.startswith("refs/tags/"):
        return RELEASE
    return CORE | (select(paths) & CHECKS)


if __name__ == "__main__":
    event = os.environ["GITHUB_EVENT_NAME"]
    ref = os.environ["GITHUB_REF"]
    paths = changed(os.environ["BASE"])
    pins = isolated_update(paths) if event == "pull_request" else None
    if sys.argv[1:] == ["--paths"]:
        if not paths:
            sys.exit("No verified comparison available")
        if pins:
            sys.exit(0)
        for path in paths:
            sys.stdout.buffer.write(os.fsencode(path) + b"\0")
        sys.exit(0)
    jobs = pins or plan(event, ref, paths)
    print("jobs=" + json.dumps(sorted(jobs)))
