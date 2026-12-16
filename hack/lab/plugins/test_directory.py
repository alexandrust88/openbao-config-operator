"""Partial directory state must never provision replacement credentials."""
import unittest
from unittest.mock import patch

import install


class DirectoryStateTests(unittest.TestCase):
    def setUp(self):
        self.objects = {}
        self.deployed = False
        for method, callback in (("apply", self.apply), ("kube", self.query), ("read_secret", self.read)):
            mocked = patch.object(install.identity, method, side_effect=callback)
            mocked.start()
            self.addCleanup(mocked.stop)
        tls = {key: key for key in ("ca.crt", "server.crt", "server.key", "client.crt", "client.key")}
        with patch.object(install, "certificates", return_value=tls):
            self.assertEqual(install.prepare_directory(None), ("ca.crt", "client.crt"))
        self.assertEqual(len(self.objects), 8)
        self.initial = self.objects.copy()

    def apply(self, objects):
        for obj in objects:
            if obj["kind"] == "Secret":
                self.objects[obj["metadata"]["name"]] = obj["stringData"]

    def query(self, *args):
        if args[3] == "deployment":
            return "deployment/lab-ldap" if self.deployed else ""
        name = args[4]
        if name not in self.objects:
            return ""
        return " ".join([name, *[key for key, value in self.objects[name].items() if value]])

    def read(self, name, namespace):
        return self.objects[name]

    def test_existing_directory_reuses_all_secrets(self):
        self.deployed = True
        with patch.object(install, "credentials", side_effect=AssertionError):
            self.assertEqual(install.prepare_directory(None), ("ca.crt", "client.crt"))
        self.assertEqual(self.objects, self.initial)

    def test_each_missing_secret_and_each_empty_key_block_reseed(self):
        for name, fields in self.initial.items():
            self.objects = self.initial.copy()
            del self.objects[name]
            with self.subTest(missing=name), self.assertRaisesRegex(RuntimeError, "partial LDAP"):
                install.prepare_directory(None)
            self.assertNotIn(name, self.objects)
            for key in fields:
                self.objects[name] = {**fields, key: ""}
                with self.subTest(name=name, key=key), self.assertRaisesRegex(RuntimeError, "invalid LDAP"):
                    install.prepare_directory(None)

    def test_no_secrets_but_existing_deployment_is_not_new(self):
        self.objects.clear()
        self.deployed = True
        with self.assertRaisesRegex(RuntimeError, "partial LDAP"):
            install.prepare_directory(None)
        self.assertFalse(self.objects)
