import importlib.util
import json
from pathlib import Path
import ssl
import unittest
from unittest.mock import Mock, patch
import urllib.error

spec = importlib.util.spec_from_file_location("nethsm_profile", Path(__file__).with_name("provider.py"))
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)


class ClientTests(unittest.TestCase):
    key_list = b'[{"id":"hsmsigning"},{"id":"hsmencryption"}]'

    def test_operator_must_see_both_keys(self):
        for payload in (b'[]', b'[{"id":"hsmsigning"}]', b'[{"id":"hsmencryption"}]', b'{}'):
            good, bad = Mock(), Mock()
            good.request.return_value = payload
            bad.request.side_effect = profile.APIError("GET", "keys", 401)
            with self.subTest(payload=payload), patch.object(profile, "Client", side_effect=[good, bad]):
                with self.assertRaisesRegex(profile.exercise.HarnessError, "both provisioned keys"):
                    profile.check_operator(8443, "certificate", "correct-password")

    def test_uses_supplied_trust_and_disables_redirects(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.object(profile.ssl, "create_default_context", return_value=context) as trust, \
                patch.object(profile.urllib.request, "build_opener") as opener:
            profile.Client(8443, "trusted-certificate", "secret")
        trust.assert_called_once_with(cadata="trusted-certificate")
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertFalse(context.check_hostname)
        self.assertTrue(any(isinstance(arg, profile.lab.NoBaoRedirect) for arg in opener.call_args.args))

    def test_provider_error_does_not_disclose_response(self):
        client = object.__new__(profile.Client)
        client.url = "https://localhost/api/v1/"
        client.auth = "hidden-auth"
        client.opener = Mock()
        client.opener.open.side_effect = urllib.error.HTTPError(client.url, 403, "secret-body", {}, None)
        with self.assertRaisesRegex(RuntimeError, r"^NetHSM GET keys/key: HTTP 403$"):
            client.request("GET", "keys/key")

    def test_bootstrap_has_no_authorization_header(self):
        client = object.__new__(profile.Client)
        client.url = "https://localhost/api/v1/"
        client.auth = "hidden-auth"
        client.opener = Mock()
        response = Mock()
        response.read.return_value = b""
        client.opener.open.return_value.__enter__ = Mock(return_value=response)
        client.opener.open.return_value.__exit__ = Mock(return_value=False)
        client.request("POST", "provision", {"adminPassphrase": "secret"}, authenticated=False)
        request = client.opener.open.call_args.args[0]
        self.assertIsNone(request.get_header("Authorization"))

    def test_operator_password_denial_is_paired_with_success(self):
        good, bad = Mock(), Mock()
        good.request.return_value = self.key_list
        bad.request.side_effect = profile.APIError("GET", "keys", 401)
        with patch.object(profile, "Client", side_effect=[good, bad]):
            profile.check_operator(8443, "certificate", "correct-password")
        good.request.assert_called_once_with("GET", "keys")
        bad.request.assert_called_once_with("GET", "keys")
        self.assertEqual(profile.base64.b64decode(good.auth), b"operator:correct-password")
        self.assertNotEqual(good.auth, bad.auth)

    def test_operator_probe_rejects_wrong_password_success(self):
        good = Mock()
        good.request.return_value = self.key_list
        with patch.object(profile, "Client", side_effect=[good, Mock()]):
            with self.assertRaisesRegex(RuntimeError, "accepted an incorrect operator password"):
                profile.check_operator(8443, "certificate", "correct-password")

    def test_operator_probe_does_not_treat_server_failure_as_auth_denial(self):
        good, bad = Mock(), Mock()
        good.request.return_value = self.key_list
        bad.request.side_effect = profile.APIError("GET", "keys", 500)
        with patch.object(profile, "Client", side_effect=[good, bad]):
            with self.assertRaises(profile.APIError) as error:
                profile.check_operator(8443, "certificate", "correct-password")
        self.assertEqual(error.exception.status, 500)

    def test_operator_probe_requires_correct_password_success(self):
        good = Mock()
        good.request.side_effect = profile.APIError("GET", "keys", 403)
        with patch.object(profile, "Client", return_value=good):
            with self.assertRaises(profile.APIError):
                profile.check_operator(8443, "certificate", "correct-password")

    def test_fresh_pkcs11_sessions_have_operator_access(self):
        pin = profile.secrets.token_urlsafe(32)
        with patch.dict(profile.os.environ, GITHUB_ACTIONS="true", LAB_HSM_IMAGE="fixture"), \
                patch.object(profile, "deploy", return_value="certificate"), \
                patch.object(profile.ssl, "PEM_cert_to_DER_cert", return_value=b"fixture"), \
                patch.object(profile.lab, "forward"), patch.object(profile, "Client"), \
                patch.object(profile, "prepare", return_value=(pin, b"public")), \
                patch.object(profile, "check_operator"), patch.object(profile.lab, "kube") as kube, \
                patch.object(profile.hsm, "rollout") as rollout, patch.object(profile.exercise, "run") as run:
            profile.main()

        self.assertEqual(kube.call_args.args, ("create", "-f", "-"))
        secret = json.loads(kube.call_args.kwargs["data"])
        self.assertEqual(secret["kind"], "Secret")
        self.assertIs(secret["immutable"], True)
        self.assertEqual(secret["metadata"]["namespace"], "openbao")
        self.assertEqual(rollout.call_args.kwargs["secret_mount"], (secret["metadata"]["name"], "/etc/nethsm"))
        self.assertNotIn(pin, repr(rollout.call_args))
        slot, = json.loads(secret["stringData"]["p11nethsm.conf"])["slots"]
        self.assertNotIn("administrator", slot)
        self.assertEqual(slot["operator"]["username"], "operator")
        self.assertTrue(slot["operator"].get("password") == pin == run.call_args.args[1]["pin"])
        self.assertEqual(slot["instances"][0]["sha256_fingerprints"], [profile.hashlib.sha256(b"fixture").hexdigest()])

    def test_seed_uses_supported_rsa_mechanisms(self):
        client = Mock()
        client.auth = profile.base64.b64encode(b"admin:secret").decode()
        client.request.return_value = b"public-pem"
        with patch.object(profile.subprocess, "run", return_value=Mock(stdout=b"public-der")):
            pin, public = profile.prepare(client)
        self.assertGreaterEqual(len(pin), 32)
        self.assertEqual(public, b"public-der")
        keys = [call.args[2] for call in client.request.call_args_list if call.args[:2] == ("POST", "keys/generate")]
        self.assertEqual({key["id"] for key in keys}, {"hsmencryption", "hsmsigning"})
        for key in keys:
            self.assertRegex(key["id"], r"^[A-Za-z0-9]{1,128}$")
        self.assertTrue(all(key["type"] == "RSA" for key in keys))
        self.assertEqual(keys[0]["mechanisms"], ["RSA_Decryption_OAEP_SHA256"])
        self.assertIn("RSA_Signature_PSS_SHA256", keys[1]["mechanisms"])


if __name__ == "__main__":
    unittest.main()
