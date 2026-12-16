"""Check the lab inventory and fail closed on missing or stale evidence."""
import unittest
from unittest.mock import patch

import kind_coverage as coverage


def obj(scope, generation=1):
    return {"metadata": {"generation": generation},
            "spec": {"openbaoNamespace": scope, "name": "withheld"},
            "status": {"observedGeneration": 1, "conditions": [
                {"type": c, "status": "True", "observedGeneration": 1} for c in ("Ready", "Synced")]}}


class Coverage(unittest.TestCase):
    def test_inventory(self):
        for profile, scopes in coverage.SCOPES.items():
            table, errors = coverage.report(profile, lambda _: [obj(scope) for scope in scopes])
            if profile == "groups":
                self.assertEqual(errors, [])
                self.assertIn("IdentityGroupMembership", table)
                _, errors = coverage.report(profile, lambda _: [obj("")])
                self.assertIn("IdentityEntityAlias missing in lab-beta", errors)
            else:
                self.assertTrue(errors and all("fields missing" in error for error in errors))
            self.assertEqual(len(table.splitlines()), 10)
            self.assertNotIn("withheld", table)

    def test_gate_requires_new_fields_but_excludes_hsm(self):
        schema = {"properties": {"externalKeyRef": {}, "name": {}, "newField": {}}}
        with patch.object(coverage, "schemas", return_value=[("PKIKey", "pkikeys", schema)]):
            _, errors = coverage.report("pki", lambda _: [obj(""), obj("lab-pki"), obj("lab-pki-2")])
            self.assertEqual(errors, ["PKIKey fields missing: newField"])

    def test_missing_and_stale(self):
        _, errors = coverage.report("pki", lambda _: [obj("", 2)])
        self.assertIn("PKIRole missing in root", errors)
        self.assertIn("PKIKey missing in lab-pki", errors)
        stale = obj("")
        stale["status"]["conditions"][0]["observedGeneration"] = 0
        self.assertFalse(coverage.current(stale))
        failed = obj("")
        failed["status"]["conditions"][1]["status"] = "False"
        self.assertFalse(coverage.current(failed))

    def test_leaf_fields(self):
        schema = {"properties": {"a": {}, "b": {}, "c": {}, "d": {},
                                 "vars": {"items": {"properties": {"key": {}, "value": {}}}}}}
        values = [{"a": False, "b": 0, "c": [], "vars": [{"key": "x"}]}]
        self.assertEqual(dict(coverage.fields(schema, values)),
                         {"a": True, "b": True, "c": True, "d": False, "vars[].key": True, "vars[].value": False})
