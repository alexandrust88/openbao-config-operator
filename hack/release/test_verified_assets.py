import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from verified_assets import check_assets, supported_tags


class PublishedAssets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.digest = hashlib.sha256(b"payload").hexdigest()
        self.payload = self.root / "install.yaml"
        self.payload.write_bytes(b"payload")
        self.manifest = self.root / "sha256sums.txt"
        self.manifest.write_text(f"{self.digest}  install.yaml\n")
        (self.root / "sha256sums.txt.sigstore.json").touch()
        self.statement = {"subject": [{"name": "install.yaml", "digest": {"sha256": self.digest}}]}

    def check(self):
        encoded = base64.b64encode(json.dumps(self.statement).encode()).decode()
        (self.root / "openbao-config-operator.intoto.jsonl").write_text(
            json.dumps({"dsseEnvelope": {"payload": encoded}})
        )
        check_assets(self.root)

    def test_exact_match(self):
        self.check()

    def test_extra_file(self):
        (self.root / "surprise").touch()
        with self.assertRaises(ValueError):
            self.check()

    def test_tamper(self):
        self.payload.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            self.check()

    def test_duplicate_subject(self):
        self.statement["subject"] *= 2
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_digest(self):
        self.statement["subject"][0]["digest"]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.check()

    def test_path_escape(self):
        self.manifest.write_text(f"{self.digest}  ../install.yaml\n")
        with self.assertRaises(ValueError):
            self.check()

    def test_withdrawn_previews_are_not_supported(self):
        self.assertEqual(supported_tags(["v0.5.0", "v1.0.0"]), ["v1.0.0"])

    def test_latest_patch_per_minor(self):
        tags = ["v1.9.9", "v2.0.0-rc.1", "v1.10.2", "v1.10.11", "v1.8.12"]
        self.assertEqual(supported_tags(tags), ["v1.10.11", "v1.9.9"])


class Export(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        sboms = self.root / "sboms"
        sboms.mkdir()
        (sboms / "chart.cdx.json").write_text('{"bomFormat":"CycloneDX","components":[{}]}')
        (sboms / "chart.spdx.json").write_text('{"spdxVersion":"SPDX-2.3","packages":[{}]}')

    def run_export(self, destination, response):
        command = self.root / ("curl" if destination == "dependency-track" else "guacone")
        command.write_text('#!/bin/sh\ncat >/dev/null\nprintf "%s\\n" "$RESPONSE"\n')
        command.chmod(0o700)
        return subprocess.run(
            [Path(__file__).with_name("export-sboms.sh"), destination],
            env={
                "PATH": f"{self.root}:{os.environ['PATH']}",
                "RUNNER_TEMP": str(self.root),
                "TAG": "v1.0.0",
                "RESPONSE": response,
                "DTRACK_URL": "https://example.invalid",
                "GUAC_GQL_URL": "https://example.invalid/query",
                "DTRACK_API_KEY": "placeholder",
                "GUAC_TOKEN": "placeholder",
            },
            capture_output=True,
            check=False,
        ).returncode

    def test_dependency_track_requires_queue_token(self):
        self.assertEqual(self.run_export("dependency-track", '{"token":"queued"}'), 0)
        self.assertNotEqual(self.run_export("dependency-track", '{}'), 0)

    def test_guac_requires_success_message(self):
        self.assertEqual(self.run_export("guac", "completed ingesting 1 documents of 1"), 0)
        self.assertNotEqual(self.run_export("guac", "completed ingestion with error"), 0)
