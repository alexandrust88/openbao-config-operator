"""Keep the lab guide aligned with the manual workflow and local entry points."""
from collections import Counter
import csv
from pathlib import Path
import re
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]


class LabGuideTests(unittest.TestCase):
    def test_field_evidence_counts(self):
        with (ROOT / "hack/coverage-evidence/spec-fields.csv").open(newline="") as ledger:
            counts = Counter(row["evidence_class"] for row in csv.DictReader(ledger))
        guide = (ROOT / "docs/project/labs/coverage-gaps.md").read_text()
        rows = re.findall(r"^\| `([a-z-]+)` \| ([0-9,]+) \|", guide, re.M)
        self.assertEqual(dict(rows), {key: f"{count:,}" for key, count in counts.items()})

    def test_scenario_selector(self):
        workflow = yaml.load((ROOT / ".github/workflows/lab.yml").read_text(), Loader=yaml.BaseLoader)
        choices = workflow["on"]["workflow_dispatch"]["inputs"]["profile"]["options"]
        guide = (ROOT / "docs/tutorials/local-lab.md").read_text()
        section = guide.split("## Choose a scenario\n", 1)[1].split("\n## ", 1)[0]
        rows = re.findall(r"^\| `([^`]+)` \| `([^`]+)` \|", section, re.M)
        ci_only = re.findall(r"^\| `([^`]+)` \| GitHub Actions only \|", section, re.M)
        for name in ci_only:
            self.assertIn(f"gh workflow run lab.yml --ref \"$ref\" -f profile={name}", guide)
        targets = set(re.findall(r"^(lab-[a-z-]+):", (ROOT / "Makefile").read_text(), re.M))
        database = (ROOT / "docs/project/labs/database-lab.md").read_text().split("\n## ", 1)[0]
        profiles = set(re.findall(r"`(db-[a-z]+)`", database))
        self.assertIn("db-<provider>", dict(rows))
        for name, command in rows:
            target = command.split("make ")[-1].split()[0]
            self.assertIn(target, targets)
            if name == "db-<provider>":
                self.assertEqual(target, "lab-database")
            else:
                self.assertEqual(target, "lab-" + name)
                profiles.add(name)
        self.assertCountEqual(["all", *ci_only, *profiles], choices)
