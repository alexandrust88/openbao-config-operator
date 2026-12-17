"""Offline checks for Flux substitutions, scoped client certificates and login assertions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cert_auth as cert
from rabbitmq import exercise as rabbitmq


class CertAuthTests(unittest.TestCase):
    def test_flux_public_material_and_real_client_identity_boundaries(self):
        self.addCleanup(cert.cleanup)
        with patch.object(cert.lab, "apply") as apply:
            cert.prepare()
        config, = apply.call_args.args[0]
        self.assertEqual(config["kind"], "ConfigMap")
        self.assertEqual(config["metadata"]["namespace"], "flux-system")
        self.assertEqual(config["metadata"]["name"], "lab-cert-public")
        self.assertEqual(set(config["data"]), {f"comet_{t}_{k}" for t in cert.SCOPES for k in ("ca", "crl")})
        root = cert.lab.ROOT
        build = os.getenv("KUSTOMIZE", str(root / "bin/kustomize"))
        yaml = subprocess.check_output([build, "build", root / "gitops/scenarios/cert-auth"], text=True)
        for key, value in config["data"].items():
            self.assertEqual(yaml.count("${" + key + "}"), 1)
            yaml = yaml.replace("${" + key + "}", value)
        self.assertNotIn("${", yaml)
        self.assertNotIn("kind: Secret", yaml)
        self.assertEqual(yaml.count("kind: CertAuthRole"), 2)
        for scope in cert.SCOPES:
            work = Path(cert._workspace.name) / scope
            remote = next(t for t in cert.SCOPES if t != scope)
            for leaf, ca, error in (("pilot", "ca.crt", ""), ("retired", "ca.crt", "certificate revoked"),
                                    ("pilot", "../" + remote + "/ca.crt", "unable to get local issuer")):
                result = subprocess.run(["openssl", "verify", "-purpose", "sslclient", "-CAfile", ca,
                                         "-crl_check", "-CRLfile", "retired.crl", leaf + ".crt"],
                                        cwd=work, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode == 0, not error)
                self.assertIn(error, result.stderr)
            for leaf in ("pilot", "wrong-san", "retired"):
                cert.Client(8200, (work / "ca.crt").read_text(), scope, leaf)
        cert.cleanup()
        self.assertFalse(work.exists())

    def test_gitops_resources_do_not_replace_rabbitmq_objects(self):
        def identity(obj):
            return (obj["apiVersion"].split("/")[0], obj["kind"], obj["metadata"]["namespace"], obj["metadata"]["name"])

        root = cert.lab.ROOT
        build = os.getenv("KUSTOMIZE", str(root / "bin/kustomize"))
        yq = os.getenv("YQ", str(root / "bin/yq"))
        owners = {identity(obj) for tenant in cert.lab.TENANTS for obj in rabbitmq.resources(tenant)}
        for path in sorted((root / "gitops/scenarios").glob("*/kustomization.yaml")):
            yaml = subprocess.check_output([build, "build", path.parent], text=True)
            objects = json.loads(subprocess.check_output([yq, "ea", "-o=json", "[.]"], input=yaml, text=True))
            for obj in objects:
                key = identity(obj)
                self.assertNotIn(key, owners, f"{path.parent.name} collides with another shared lab resource: {key}")
                owners.add(key)

    def test_denial_needs_a_login_rejection(self):
        client = Mock()
        for result in ((403, {"errors": ["permission denied"]}), (200, {}), (500, {})):
            client.request.return_value = result
            with self.assertRaises(RuntimeError):
                cert.verify(client, "root", False)
        client.request.return_value = 400, {"errors": ["no chain matching all constraints could be found"]}
        cert.verify(client, "root", False)

    def test_unexpected_policy_read_fails_and_revokes_session(self):
        client = Mock()
        auth = {"metadata": {"cert_name": "pilot"}, "policies": ["comet-read"], "client_token": "fixture"}
        client.request.side_effect = [(200, {"auth": auth}), (200, {}), (200, {}), (204, {})]
        with self.assertRaisesRegex(RuntimeError, "policy read"):
            cert.verify(client, "cirrus", True)
        self.assertEqual(client.request.call_args.args[:3], ("cirrus", "POST", "auth/token/revoke-self"))
