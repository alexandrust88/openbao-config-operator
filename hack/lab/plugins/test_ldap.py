"""Offline checks for directory provisioning, operator inputs and the access matrix."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import install
import verify


class DirectoryTests(unittest.TestCase):
    def test_plugin_archive_pins(self):
        folder = Path(__file__).resolve().parent
        names = {f"openbao-plugin-{kind}_linux_{target}.tar.gz"
                 for kind in ("auth-ldap", "secrets-ldap", "auth-radius") for target in ("amd64_v1", "arm64_v8")}
        lines = (folder / "plugins.sha256").read_text().splitlines()
        self.assertEqual(len(lines), 6)
        self.assertEqual({line.split()[1] for line in lines}, names)
        for line in lines:
            self.assertRegex(line, r"^[a-f0-9]{64}  ")
        with tempfile.TemporaryDirectory() as temp:
            for cmd, body in {"kubectl": 'echo "$ARCH"', "curl": 'touch "${!#}"',
                              "tar": "touch extracted; exit 1"}.items():
                stub = Path(temp, cmd)
                stub.write_text("#!/bin/bash\n" + body + "\n")
                stub.chmod(0o700)
            for arch in ("amd64", "arm64"):
                env = dict(os.environ, ARCH=arch, PATH=temp + ":" + os.environ["PATH"],
                           LAB_BAO_BASE_IMAGE="fixture", LAB_CONTEXT="kind-fixture")
                result = subprocess.run(["bash", folder / "build-image.sh", temp], env=env,
                                        capture_output=True, cwd=temp, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("FAILED", result.stdout)
                self.assertFalse(Path(temp, "extracted").exists())

    def test_optional_radius_build_retains_ldap_and_ignores_stale_binaries(self):
        folder = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as temp:
            for cmd, body in {"kubectl": "echo amd64", "curl": 'touch "${!#}"', "tar": 'echo "$3"',
                              "shasum": 'if [[ $3 == -c ]]; then cat >/dev/null; else cat; fi',
                              "docker": "exit 0", "kind": "exit 0"}.items():
                stub = Path(temp, cmd)
                stub.write_text("#!/bin/bash\n" + body + "\n")
                stub.chmod(0o700)
            for radius in ("true", "false"):
                env = dict(os.environ, LAB_RADIUS=radius, PATH=temp + ":" + os.environ["PATH"],
                           KIND=str(Path(temp, "kind")), LAB_BAO_BASE_IMAGE="fixture", LAB_CONTEXT="kind-fixture")
                subprocess.run(["bash", folder / "build-image.sh", temp], env=env, capture_output=True,
                               cwd=temp, check=True)
                dockerfile = Path(temp, "Dockerfile").read_text()
                for kind in ("auth-ldap", "secrets-ldap", "auth-radius"):
                    expected = kind.endswith("ldap") or radius == "true"
                    self.assertEqual("openbao-plugin-" + kind in dockerfile, expected)
                    self.assertEqual("LICENSE." + kind in dockerfile, expected)

    def test_scoped_users_and_groups(self):
        names = {scope + "-" + role for scope in install.TENANTS for role in install.ROLES}
        ldif = install.directory_ldif(dict.fromkeys(names, "fixture"), "reader")
        self.assertEqual(ldif.count("objectClass: groupOfNames"), 12)
        for name in names:
            self.assertIn(f"member: uid={name},ou=people,{install.BASE}", ldif)
            self.assertIn(f"mail: {name}@example.org", ldif)
        self.assertNotIn("member: uid=federation", ldif)
        self.assertNotIn("member: uid=root-backup", ldif)

    def test_operator_contract(self):
        seen = set()
        for scope in install.TENANTS:
            objects = install.resources(scope, "test-ca", "test-client")
            for item in objects:
                uid = (item["kind"], item["metadata"]["name"])
                self.assertNotIn(uid, seen)
                seen.add(uid)
                spec = item["spec"]
                self.assertEqual(spec.get("openbaoNamespace"), None if scope == "root" else "lab-" + scope)
                if item["kind"].endswith("Config"):
                    self.assertEqual(spec["certificate"], "test-ca")
                    self.assertFalse(spec["insecureTLS"])
                    self.assertNotIn("bindPass", spec)
                if item["kind"] == "LDAPSecretsStaticRole":
                    self.assertEqual(spec["dn"], f"uid={scope}-backup,ou=services,{install.BASE}")
                if item["kind"] == "LDAPAuthGroup" and spec["name"] != "personal":
                    self.assertTrue(spec["name"].startswith(scope + "-"))
                    self.assertEqual(spec["deletionPolicy"], "Delete")
            kinds = {item["kind"] for item in objects if item["kind"].startswith("LDAP")}
            self.assertEqual(kinds, {"LDAPAuthConfig", "LDAPAuthUser", "LDAPAuthGroup",
                                     "LDAPSecretsConfig", "LDAPSecretsStaticRole", "LDAPSecretsDynamicRole"})
            names = {o["metadata"]["name"] for o in objects if o["kind"] == "ACLPolicy"}
            config = next(o["spec"] for o in objects if o["kind"] == "LDAPAuthConfig")
            self.assertIn(config["policyRefs"][0]["name"], names)

    def test_foreign_folder_grants_fail_closed(self):
        for index in range(4):
            replies = [(403, {})] * 4
            replies[index] = (200, {})
            bao = Mock()
            bao.request.side_effect = [(200, {"data": {"entity_id": "falcon"}})] + replies
            with self.assertRaises(RuntimeError):
                verify.deny_foreign_folders(bao, "beta", "fixture", "alpha-admin")

    def test_bind_uses_directory_service_and_checks_full_dn(self):
        with patch.object(subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = f"dn:uid=fixture,ou=dynamic,{install.BASE}\n"
            verify.bind("fixture", "dynamic", "dummy-value")
            self.assertIn(f"ldaps://{install.DIRECTORY}:6360", run.call_args.args[0])
            run.return_value.stdout = f"dn:uid=fixture,ou=services,{install.BASE}\n"
            with self.assertRaisesRegex(RuntimeError, "identity"):
                verify.bind("fixture", "dynamic", "dummy-value")

    def test_credentials_pass_only_on_stdin(self):
        with patch.object(subprocess, "run") as run:
            run.return_value.returncode = 49
            run.return_value.stderr = "Invalid credentials (49)"
            verify.bind("fixture", "dynamic", "dummy-value", valid=False)
            self.assertNotIn("dummy-value", str(run.call_args.args))
            self.assertEqual(run.call_args.kwargs["input"], "dummy-value")
            run.return_value.returncode = 255
            with self.assertRaises(RuntimeError):
                verify.bind("fixture", "dynamic", "dummy-value", valid=False)
            run.return_value.stderr = "Can't contact LDAP server (-1)"
            with self.assertRaisesRegex(RuntimeError, "connection or TLS"):
                verify.bind("fixture", "dynamic", "dummy-value", valid=False)
            run.return_value.stderr = "connection refused"
            with self.assertRaises(RuntimeError):
                verify.bind("fixture", "dynamic", "dummy-value", valid=False)

    def test_login_cleanup_even_after_assertion(self):
        bao = Mock()
        bao.request.side_effect = [(200, {"auth": {"client_token": "fixture", "policies": []}}), (204, {})]
        with self.assertRaises(RuntimeError), verify.login(bao, "alpha", "user", "fixture"):
            self.fail("unexpected admission")
        self.assertEqual(bao.request.call_args.args[2], "auth/token/revoke-self")

    def test_certificate_chain_and_san(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            install.certificates(path)
            for name, purpose in (("server", "sslserver"), ("client", "sslclient")):
                args = ["openssl", "verify", "-purpose", purpose, "-CAfile", "ca.crt"]
                if name == "server":
                    args += ["-verify_hostname", install.DIRECTORY]
                subprocess.run([*args, name + ".crt"], check=True, cwd=path, capture_output=True)
