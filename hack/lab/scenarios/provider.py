"""Use OpenBao as the issuer for an application with a public PKCE client."""
import base64
import hashlib
import json
import secrets
import subprocess
import time
import urllib.request

import identity as lab

PATH = "identity/oidc/provider/orion/"
ISSUER = "https://openbao-active.openbao.svc:8200/v1/lab-orion/" + PATH.rstrip("/")
REDIRECT = "http://localhost:8250/oidc/callback"


def prepare():
    lab.apply([lab.secret("orion-login", lab.NAMESPACE,
                          {user: secrets.token_hex(24) for user in ("captain", "observer")})])


def resource_id(kind, name):
    value = lab.kube("-n", lab.NAMESPACE, "get", kind + ".identity.obco.dev", name,
                     "-o", "jsonpath={.status.id}").strip()
    if not value:
        raise RuntimeError("missing " + kind + " ID")
    return value


def authorization(client):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, {"client_id": client, "response_type": "code", "redirect_uri": REDIRECT,
                      "scope": "openid orion-profile", "nonce": secrets.token_urlsafe(),
                      "state": secrets.token_urlsafe(), "code_challenge": challenge, "code_challenge_method": "S256"}


def authorize(bao, user, password, params):
    status, data = bao.request("orion", "POST", "auth/orion/login/" + user, {"password": password})
    lab.expect(status, 200, "orion login")
    session = data["auth"]["client_token"]
    try:
        status, response = bao.request("orion", "POST", PATH + "authorize", params, token=session)
        lab.expect(status, 400 if user == "observer" else 200, "orion authorization")
        if response.get("state") != params["state"]:
            raise RuntimeError("authorization state mismatch")
        if user == "observer":
            if (response.get("code") or response.get("error") != "access_denied"
                    or "client assignment" not in response.get("error_description", "")):
                raise RuntimeError("expected assignment denial")
            return None
        return response["code"]
    finally:
        status, _ = bao.request("orion", "POST", "auth/token/revoke-self", {}, token=session)
        lab.expect(status, 204, "orion logout")


def verify_id_token(token, keys, client, entity, nonce):
    # Keep the token off argv and verify using the runtime's JWK implementation.
    result = subprocess.run(["node", "-e", """
const crypto = require("node:crypto");
const {token, keys} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const [header, payload, signature] = token.split(".");
const {alg, kid} = JSON.parse(Buffer.from(header, "base64url"));
const key = keys.find(k => k.kid === kid && k.kty === "RSA");
if (!key || alg !== "RS256" || !crypto.verify("RSA-SHA256", Buffer.from(header + "." + payload),
    crypto.createPublicKey({key, format:"jwk"}), Buffer.from(signature, "base64url"))) process.exit(1);
"""], input=json.dumps({"token": token, "keys": keys}), text=True, capture_output=True, timeout=10)
    if result.returncode or token.count(".") != 2:
        raise RuntimeError("orion ID token signature mismatch")
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    expected = {"iss": ISSUER, "sub": entity, "aud": client, "nonce": nonce, "crew": "orion-captain"}
    if any(claims.get(k) != v for k, v in expected.items()) or claims.get("exp", 0) <= time.time():
        raise RuntimeError("orion ID token claims mismatch")


def test():
    client = resource_id("oidcclients", "orion-console")
    entity = resource_id("identityentities", "orion-captain")
    credentials = lab.read_secret("orion-login", lab.NAMESPACE)
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        status, discovery = bao.request("orion", "GET", PATH + ".well-known/openid-configuration")
        lab.expect(status, 200, "orion discovery")
        if discovery["issuer"] != ISSUER or discovery["jwks_uri"] != ISSUER + "/.well-known/keys":
            raise RuntimeError("unexpected issuer or JWKS URI")
        authorize(bao, "observer", credentials["observer"], authorization(client)[1])
        verifier, params = authorization(client)
        code = authorize(bao, "captain", credentials["captain"], params)
        grant = {"grant_type": "authorization_code", "client_id": client, "code": code,
                 "redirect_uri": REDIRECT, "code_verifier": verifier}
        status, tokens = bao.request("orion", "POST", PATH + "token", grant)
        lab.expect(status, 200, "orion PKCE exchange")
        status, jwks = bao.request("orion", "GET", PATH + ".well-known/keys")
        lab.expect(status, 200, "orion JWKS")
        verify_id_token(tokens["id_token"], jwks["keys"], client, entity, params["nonce"])
        request = urllib.request.Request(bao.base + PATH + "userinfo", headers={
            "X-Vault-Namespace": "lab-orion", "Authorization": "Bearer " + tokens["access_token"]})
        with bao.opener.open(request, timeout=30) as response:
            info = json.load(response)
        if info.get("sub") != entity or info.get("crew") != "orion-captain":
            raise RuntimeError("unexpected UserInfo identity or scope")
        status, replay = bao.request("orion", "POST", PATH + "token", grant)
        lab.expect(status, 400, "orion code replay")
        if replay.get("error") != "invalid_grant" or "access_token" in replay:
            raise RuntimeError("unexpected replay response")
