"""Enroll a disposable user and exercise OpenBao's two-phase login with an independent authenticator."""
import base64
import hmac
import json
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import identity as lab

SCOPES = ("root", "nimbus")


def prepare():
    lab.apply([lab.secret("oriole-" + scope + "-login", lab.NAMESPACE, {"password": secrets.token_hex(24)})
               for scope in SCOPES])


def authenticator(url, now):
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    if (parsed.scheme != "otpauth" or parsed.netloc != "totp" or params.get("algorithm") != ["SHA256"]
            or params.get("period") != ["30"] or params.get("digits") != ["8"]):
        raise RuntimeError("unexpected enrollment parameters")
    seed = params["secret"][0]
    key = base64.b32decode(seed + "=" * (-len(seed) % 8))
    digest = hmac.digest(key, (int(now) // 30).to_bytes(8, "big"), "sha256")
    offset = digest[-1] & 15
    value = int.from_bytes(digest[offset:offset + 4], "big") & 0x7fffffff
    return f"{value % 100000000:08d}"


def resource_id(kind, name):
    current = json.loads(lab.kube("-n", lab.NAMESPACE, "get", kind + ".identity.obco.dev", name, "-o", "json"))
    if not current["status"].get("id"):
        raise RuntimeError("missing identity resource ID")
    return current["status"]["id"]


def challenge(bao, scope, user, method):
    status, response = bao.request(scope, "POST", "auth/oriole/login/navigator", user)
    lab.expect(status, 200, scope + " password phase")
    auth = response["auth"]
    if auth.get("client_token"):
        raise RuntimeError("password alone issued a session")
    requirement = auth["mfa_requirement"]
    methods = requirement["mfa_constraints"]["oriole-" + scope]["any"]
    if (not requirement.get("mfa_request_id") or len(methods) != 1 or methods[0]["id"] != method
            or methods[0]["type"] != "totp" or methods[0].get("uses_passcode") is not True):
        raise RuntimeError("unexpected MFA challenge")
    return requirement["mfa_request_id"]


def validate(bao, scope, request_id, method, code, accepted):
    payload = {"mfa_request_id": request_id, "mfa_payload": {method: [code]}}
    status, response = bao.request(scope, "POST", "sys/mfa/validate", payload)
    if accepted:
        lab.expect(status, 200, scope + " second factor")
        return response["auth"]
    lab.expect(status, 403, scope + " rejected factor")
    if response.get("auth") or not any("MFA credentials not supplied or incorrect" in err
                                      for err in response.get("errors", [])):
        raise RuntimeError("unexpected MFA denial")


def exercise(bao, scope):
    name = "oriole-" + scope
    method = resource_id("mfamethods", name)
    entity = resource_id("identityentities", name)
    admin = lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"]
    target = {"method_id": method, "entity_id": entity}
    status, result = bao.request(scope, "POST", "identity/mfa/method/totp/admin-generate", target, admin)
    lab.expect(status, 200, scope + " enroll TOTP")
    url = result["data"]["url"]
    try:
        verify_login(bao, scope, method, entity, url)
    finally:
        status, _ = bao.request(scope, "POST", "identity/mfa/method/totp/admin-destroy", target, admin)
        lab.expect(status, 204, scope + " remove TOTP enrollment")


def verify_login(bao, scope, method, entity, url):
    user = lab.read_secret("oriole-" + scope + "-login", lab.NAMESPACE)
    request_id = challenge(bao, scope, user, method)
    code = authenticator(url, time.time())
    invalid = str((int(code[0]) + 1) % 10) + code[1:]
    validate(bao, scope, request_id, method, invalid, False)
    auth = validate(bao, scope, request_id, method, code, True)
    token = auth["client_token"]
    try:
        if not token or auth["entity_id"] != entity or set(auth["policies"]) != {"oriole-session"}:
            raise RuntimeError("MFA issued an unexpected identity or policy set")
        lab.expect(bao.request(scope, "GET", "auth/token/lookup-self", token=token)[0], 200, "session lookup")
        lab.expect(bao.request(scope, "GET", "sys/policies/acl/default", token=token)[0], 403, "ACL boundary")
        next_id = challenge(bao, scope, user, method)
        if next_id == request_id:
            raise RuntimeError("MFA reused a completed request")
        validate(bao, scope, next_id, method, code, False)
    finally:
        lab.expect(bao.request(scope, "POST", "auth/token/revoke-self", {}, token)[0], 204, "revoke MFA session")
    print(f"{scope}: password challenged, valid TOTP accepted, incorrect and reused codes denied")


def test():
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        for scope in SCOPES:
            exercise(bao, scope)
