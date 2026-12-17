"""Cross-check standalone manifests and workflow pins against the shared inventory."""

import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]


class Inventory(unittest.TestCase):
    def test_release(self):
        data = json.loads((ROOT / "inventory/releases.json").read_text())
        tag = data["fixture"]
        self.assertRegex(data["releases"][tag]["amd64SpdxSha256"], r"^[a-f0-9]{64}$")
        for version, record in data["releases"].items():
            self.assertRegex(version, r"^v\d+\.\d+\.\d+$")
            self.assertRegex(record["commit"], r"^[a-f0-9]{40}$")
            self.assertRegex(record["imageDigest"], r"^sha256:[a-f0-9]{64}$")
        subject = f'https://github.com/{data["repository"]}/.github/workflows/release.yml@refs/tags/{tag}'
        for policy in ("kyverno", "sigstore"):
            self.assertIn("subject: " + subject + "\n", (ROOT / f"config/admission/{policy}.yaml").read_text())
        for path in (".github/workflows/guac.yml", ".github/workflows/verify-release.yml",
                     "hack/release/verify-release.sh", "hack/e2e/release-admission.sh"):
            text = (ROOT / path).read_text()
            self.assertNotIn(tag, text, path)
            self.assertIn("inventory/releases.json", text, path)

    def test_tools(self):
        tools = (ROOT / "inventory/tools.mk").read_text()
        names = re.findall(r"^(\w+) \?= ", tools, re.M)
        self.assertIn("BUILDKIT_IMAGE", names)
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("include inventory/tools.mk", (ROOT / "Makefile").read_text())
        self.assertNotRegex((ROOT / ".github/workflows/release.yml").read_text(), r"moby/buildkit:v[0-9]")

    def test_evidence_is_bound_to_commit_and_tag(self):
        for tag, sha, expected in (("old", "a", "legacy"), ("old", "b", "current"),
                                   ("new", "a", "current"), ("unknown", "a", "current")):
            records = {"old": {"commit": "a" * 40, "legacyEvidence": True}, "new": {"commit": "a" * 40}}
            result = subprocess.check_output(
                ["jq", "-er", "--arg", "tag", tag, "--arg", "sha", sha * 40,
                 "-f", str(ROOT / "hack/release/evidence.jq")],
                input=json.dumps({"releases": records}), text=True)
            self.assertEqual(result.strip(), expected)

    def test_quality_pins(self):
        text = (ROOT / "inventory/quality.pins").read_text()
        pairs = re.findall(r"^([A-Z_]+)_VERSION=v[0-9.]+\n\1_SHA256=[a-f0-9]{64}$", text, re.M)
        self.assertIn("TRIVY", pairs)
        self.assertEqual(len(pairs) * 2, sum(not line.startswith("#") for line in text.splitlines()))
        for path in (".github/actions/release-quality/action.yml", ".github/workflows/ci.yml"):
            workflow = (ROOT / path).read_text()
            self.assertIn("source hack/ci/quality-pins.sh", workflow)
            self.assertNotIn("TRIVY_VERSION:", workflow)

    def test_release_builder_and_scan_coverage(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        for job in ("dry-run", "image"):
            body = workflow.split(f"\n  {job}:\n", 1)[1].split("\n\n  ", 1)[0]
            self.assertIn("RELEASE_BUILDER: ${{ needs.version.outputs.builder }}", body)
        verify = (ROOT / ".github/workflows/verify-release.yml").read_text()
        for path in ("Dockerfile", ".dockerignore", "go.mod", "go.sum", "inventory/tools.mk"):
            self.assertIn(f"      - {path}\n", verify)
        self.assertIn(r"\.github/actions/setup-cosign/", (ROOT / ".github/workflows/pages.yml").read_text())

    def test_download_cache_respects_pin(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            old = folder / "helm-v0.0.1"
            old.touch()
            (folder / "helm").symlink_to(old)
            result = subprocess.run(
                ["make", "helm", f"LOCALBIN={folder}", "HOST_OS=missing", "HOST_ARCH=unknown",
                 "HELM_VERSION=v0.0.1", "HELM_SHA256_missing_unknown="],
                cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no sha256 pinned", result.stderr)

    def test_scanner_pins_are_data(self):
        reader = ROOT / "hack/ci/quality-pins.sh"
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "inventory").mkdir()
            pins = folder / "inventory/quality.pins"
            valid = "TRIVY_VERSION=v1.2.3\n"
            for text in (valid, valid * 2, valid + "TRIVY_SHA256=$(touch executed)\n", "PATH=/tmp\n"):
                pins.write_text(text)
                result = subprocess.run(["bash", "-eu", "-c", 'source "$1"; echo "$TRIVY_VERSION"', "_", reader],
                                        cwd=folder, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode == 0, text == valid)
                self.assertFalse((folder / "executed").exists())

    def test_digest_change_reselects_cached_tool_without_downloading(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            for digest in ("a" * 64, "b" * 64):
                cached = folder / f"kind-v0.0.1-{digest}"
                cached.touch(mode=0o755)
                subprocess.run(["make", "kind", f"LOCALBIN={folder}", "HOST_OS=linux", "HOST_ARCH=amd64",
                                "KIND_VERSION=v0.0.1", f"KIND_SHA256_linux_amd64={digest}"],
                               cwd=ROOT, check=True)
                self.assertEqual((folder / "kind").resolve(), cached.resolve())

    def test_verifier_rejects_another_image_before_signature_lookup(self):
        data = json.loads((ROOT / "inventory/releases.json").read_text())
        tag = data["fixture"]
        record = data["releases"][tag]
        digest = "sha256:" + "0" * 64
        self.assertNotEqual(digest, record["imageDigest"])
        result = subprocess.run(
            [ROOT / "hack/release/verify-release.sh", tag], cwd=ROOT, text=True, capture_output=True,
            env={"PATH": os.environ["PATH"], "SOURCE_SHA": record["commit"], "IMAGE_DIGEST": digest,
                 "CHART_DIGEST": digest, "GITHUB_EVENT_NAME": "pull_request"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release image differs from the admission fixture", result.stderr)
