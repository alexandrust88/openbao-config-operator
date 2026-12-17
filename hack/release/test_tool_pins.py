"""Catch split Renovate updates before Linux downloads the wrong tool version."""

from pathlib import Path
import re
import unittest


class ToolPins(unittest.TestCase):
    def test_attachment_versions_match_downloads(self):
        inventory = (Path(__file__).resolve().parents[2] / "inventory/tools.mk").read_text()
        versions = dict(re.findall(r"^([A-Z_]+)_VERSION \?= (\S+)$", inventory, re.M))
        pins = re.findall(
            r"^# renovate: datasource=github-release-attachments depName=\S+ version=(\S+)\n"
            r"([A-Z_]+)_SHA256_(\w+) \?= [0-9a-f]{64}$", inventory, re.M)
        self.assertTrue(pins)
        for tag, tool, platform in pins:
            with self.subTest(tool=tool, platform=platform):
                self.assertEqual(tag.split("/")[-1], versions[tool])
