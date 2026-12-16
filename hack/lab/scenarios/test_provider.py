"""Offline regression checks for the lab's public OIDC application."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import provider as scenario


class ProviderTests(unittest.TestCase):
    def test_s256(self):
        verifier, params = scenario.authorization("console")
        self.assertEqual(params["code_challenge_method"], "S256")
        self.assertEqual(base64.urlsafe_b64decode(params["code_challenge"] + "="),
                         hashlib.sha256(verifier.encode()).digest())

    def test_reject_unrelated_denial(self):
        bao = Mock()
        bao.request.side_effect = [(200, {"auth": {"client_token": "session"}}),
                                   (400, {"state": "a", "error": "access_denied"}),
                                   (204, {})]
        with self.assertRaisesRegex(RuntimeError, "assignment denial"):
            scenario.authorize(bao, "observer", None, {"state": "a"})
        self.assertEqual(bao.request.call_args.args[2], "auth/token/revoke-self")

    def test_signed_claims(self):
        data = json.loads(subprocess.check_output(["node", "-e", """
const crypto = require("node:crypto");
const pair = crypto.generateKeyPairSync("rsa", {modulusLength:2048});
const encode = obj => Buffer.from(JSON.stringify(obj)).toString("base64url");
const payload = encode({alg:"RS256",kid:"test"}) + "." + encode({
    iss:process.argv[1], sub:"pilot", aud:"app", nonce:"abc", crew:"orion-captain", exp:Date.now()/1000+60});
const sig = crypto.sign("RSA-SHA256", Buffer.from(payload), pair.privateKey).toString("base64url");
console.log(JSON.stringify({token:payload+"."+sig,key:{...pair.publicKey.export({format:"jwk"}),kid:"test"}}));
""", scenario.ISSUER]))
        scenario.verify_id_token(data["token"], [data["key"]], "app", "pilot", "abc")
        with self.assertRaisesRegex(RuntimeError, "claims mismatch"):
            scenario.verify_id_token(data["token"], [data["key"]], "app", "pilot", "other")
        with self.assertRaisesRegex(RuntimeError, "signature mismatch"):
            scenario.verify_id_token(data["token"], [], "app", "pilot", "abc")
