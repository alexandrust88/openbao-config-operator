"""Run the release smoke script offline, keeping the real pod checks in jq."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


RELEASE = Path(__file__).resolve().parent
REPO = "ghcr.io/example/openbao-config-operator"
IMAGE = REPO + "@sha256:" + "a" * 64


def pod(image=IMAGE, ready=True):
    return {
        "spec": {"containers": [{"name": "manager", "image": image}]},
        "status": {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "True"}],
            "containerStatuses": [{"name": "manager", "ready": ready}],
        },
    }


class ChartSmoke(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "hack/release").mkdir(parents=True)
        (self.root / "hack/release/check-version.sh").symlink_to(RELEASE / "check-version.sh")
        (self.root / "hack/ci").mkdir()
        (self.root / "hack/ci/kind-mirror.sh").symlink_to(RELEASE.parent / "ci/kind-mirror.sh")
        (self.root / "hack/e2e").mkdir()
        checker = self.root / "hack/e2e/check-kind.sh"
        checker.write_text("""#!/bin/sh
set -eu
test "$1" = test/helm-kind/smoke
test "$3" = kind-obco-release-42-1
NAMESPACE=openbao-config-operator exec bash "$1/pods.sh"
""")
        checker.chmod(0o700)
        (self.root / "test").symlink_to(RELEASE.parents[1] / "test")
        (self.root / "bin").mkdir()
        for name in ("make", "kubectl", "helm", "kind", "yq"):
            stub = self.root / "bin" / name
            stub.write_text("""#!/bin/sh
set -eu
echo "${0##*/} $*" >>calls
case "${0##*/} $*" in
    "yq "*) echo "$INSTALL_IMAGE" ;;
    "make create-test-e2e "*)
        echo "$KUBECONFIG" >config-path
        if [ "$OCCUPIED" = 1 ]; then exit 1; fi
        touch "$KUBECONFIG" ;;
    "kubectl config current-context") echo "kind-obco-release-42-1" ;;
    "kubectl -n openbao-config-operator get pods "*) echo "$PODS" ;;
    "helm install "*) exit 0 ;;
    "kind delete cluster "*) exit 0 ;;
    *) exit 2 ;;
esac
""")
            stub.chmod(0o700)

    def smoke(self, pods, expected=IMAGE, occupied=False):
        (self.root / "calls").write_text("")
        result = subprocess.run(
            ["bash", RELEASE / "smoke-chart.sh", "v1.0.0", "assets"],
            cwd=self.root, capture_output=True, text=True, timeout=10,
            env={
                "PATH": f"{self.root}/bin:{os.environ['PATH']}",
                "TMPDIR": str(self.root),
                "GITHUB_REPOSITORY": "Example/openbao-config-operator",
                "GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "1",
                "OCCUPIED": str(int(occupied)), "INSTALL_IMAGE": expected, "PODS": json.dumps({"items": pods}),
            },
        )
        calls = (self.root / "calls").read_text().splitlines()
        if expected == IMAGE:
            if not occupied:
                self.assertEqual(calls[-1], "kind delete cluster --name obco-release-42-1")
            config = Path((self.root / "config-path").read_text().strip())
            self.assertFalse(config.parent.exists(), "temporary kubeconfig directory leaked")
        return result, calls

    def test_failed_creation_preserves_existing_cluster(self):
        result, calls = self.smoke([], occupied=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call.startswith(("kind delete", "helm install")) for call in calls))

    def test_verified_install(self):
        result, calls = self.smoke([pod(), pod()])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("helm install openbao-config-operator assets/openbao-config-operator-1.0.0.tgz "
                      "--verify --keyring .github/pgp-public-key.asc", "\n".join(calls))

    def test_rejects_wrong_image_unready_or_empty_rollout(self):
        terminating = pod()
        terminating["metadata"] = {"deletionTimestamp": "2026-01-01T00:00:00Z"}
        unready = pod()
        unready["status"]["conditions"][0]["status"] = "False"
        for pods in ([pod(), pod(REPO + "@sha256:" + "b" * 64)], [pod(), pod(ready=False)],
                     [terminating], [unready], []):
            with self.subTest(pods=pods):
                result, _ = self.smoke(pods)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Expected all manager pods to be Ready", result.stderr)

    def test_unpinned_installer_stops_before_cluster_creation(self):
        result, calls = self.smoke([], expected=REPO + ":v1.0.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("digest-pinned manager image", result.stderr)
        self.assertFalse(any(call.startswith("make ") for call in calls))
