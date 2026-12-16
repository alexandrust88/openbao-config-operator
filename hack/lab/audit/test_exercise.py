"""Offline checks for the same in-pod filter used by the audit lab."""
import csv
import json
import subprocess
import unittest
from unittest.mock import patch

import exercise as audit


class AuditTest(unittest.TestCase):
    def test_examples_cover_configurable_fields(self):
        simple, advanced = audit.manifests()
        with (audit.lab.ROOT / "hack/coverage-evidence/spec-fields.csv").open() as source:
            fields = {r["field"].split(".")[1] for r in csv.DictReader(source) if r["kind"] == "Audit"}
        self.assertEqual(set(simple["spec"]) | set(advanced["spec"]), fields - {"openbaoNamespace"})
        self.assertEqual(simple["spec"]["deletionPolicy"], "Orphan")
        self.assertEqual(advanced["spec"]["deletionPolicy"], "Delete")
        self.assertEqual(advanced["spec"]["optionsSecretRefs"]["mode"], {"name": "lab-audit-format", "key": "mode"})
        self.assertNotEqual(audit.name(simple), audit.name(advanced))
        self.assertEqual(advanced["spec"]["options"]["log_raw"], "false")
        self.assertNotIn("obco.dev/allow-destructive-delete", advanced["metadata"].get("annotations", {}))

    def test_admission_rejection_must_be_specific(self):
        simple, _ = audit.manifests()
        with patch.object(audit.lab, "kube", side_effect=audit.lab.KubectlError([], "connection lost")):
            with self.assertRaises(audit.lab.KubectlError):
                audit.preflight(simple)
        with patch.object(audit.lab, "kube", return_value=""):
            with self.assertRaisesRegex(RuntimeError, "passed admission"):
                audit.preflight(simple)

    def test_actual_log_permissions_and_description(self):
        for obj in audit.manifests():
            spec = obj["spec"]
            entry = {"type": "file", "local": spec.get("local", False), "description": spec.get("description", ""),
                     "options": {**spec["options"], "mode": audit.MODE}}
            with patch.object(audit.lab, "kube", return_value="600\n") as kube:
                audit.check_device(obj, entry, ("exec",))
                kube.assert_called_once_with("exec", "stat", "-c", "%a", spec["options"]["file_path"])
                with self.assertRaisesRegex(RuntimeError, "settings"):
                    audit.check_device(obj, {**entry, "description": "changed"}, ("exec",))
                kube.return_value = "644\n"
                with self.assertRaisesRegex(RuntimeError, "permissions"):
                    audit.check_device(obj, entry, ("exec",))

    def test_delivery_privacy_and_silence(self):
        records = []
        for op in ("write", "read"):
            for phase in ("request", "response"):
                event = {"type": phase, "request": {"id": op, "path": "secret/data/test"}}
                if (op, phase) in (("write", "request"), ("read", "response")):
                    event.setdefault(phase, {})["data"] = {"data": {"probe": "hmac-sha256:expected"}}
                records.append(json.dumps(event, separators=(",", ":")))

        def check(lines, enabled, expected):
            header = "canary hmac-sha256:expected secret/data/test write read " + str(int(enabled))
            result = subprocess.run(["awk", audit.CHECK], input="\n".join([header, *lines]) + "\n",
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, expected)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr, "")

        check(records, True, 0)
        check(records, False, 1)
        check(["{}"], False, 0)
        check([], False, 1)
        check([*records, '{"probe":"canary"}'], True, 1)
        check([*records[:-1], records[-1].replace("expected", "other")], True, 1)
        check([*records[:-1], records[-1].replace("read", "different")], True, 1)
        for i in range(len(records)):
            check(records[:i] + records[i+1:], True, 1)
