"""Use scoped Kubernetes logins to sign SSH user certificates and validate single-use codes."""
import json
from pathlib import Path
import re
import subprocess
import tempfile

import identity as lab

SCOPES = ("root", "talon")
SIGN = "falcon-ssh/sign/operator"
CODE = "falcon-totp/code/pilot"


def prepare():
    ca = lab.kube("-n", lab.NAMESPACE, "get", "configmap", "kube-root-ca.crt", "-o", r"jsonpath={.data.ca\.crt}")
    if not ca.startswith("-----BEGIN CERTIFICATE-----"):
        raise RuntimeError("missing Kubernetes namespace CA")
    accounts = [lab.obj("ServiceAccount", "falcon-" + scope, automountServiceAccountToken=False)
                for scope in SCOPES]
    lab.apply([*accounts, lab.secret("falcon-talon-ca", lab.NAMESPACE, {"ca.crt": ca})])


def keygen(*args, data=None):
    return subprocess.run(["ssh-keygen", *args], input=data, text=True, capture_output=True,
                          check=True, timeout=15).stdout


def public_key():
    work = lab.ROOT / ".tmp"
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        path = Path(temp) / "pilot"
        keygen("-q", "-t", "ed25519", "-N", "", "-f", str(path))
        return path.with_suffix(".pub").read_text()


def inspect_certificate(cert, ca, key):
    details = keygen("-Lf", "-", data=cert)
    for label, expected in (("Signing CA", ca), ("Public key", key)):
        fingerprint = keygen("-lf", "-", data=expected).split()[1]
        if not any(line.strip().startswith(label + ":") and fingerprint in line.split()
                   for line in details.splitlines()):
            raise RuntimeError(f"SSH certificate {label} fingerprint mismatch")
    principals = details.partition("Principals:")[2].partition("Critical Options:")[0].split()
    if "user certificate" not in details or principals != ["pilot"]:
        raise RuntimeError("unexpected SSH certificate type or principals")


def sign(bao, scope, token, ca):
    key = public_key()
    request = {"public_key": key, "valid_principals": "pilot", "ttl": "2m"}
    status, result = bao.request(scope, "POST", SIGN, request, token)
    lab.expect(status, 200, scope + " SSH signing")
    inspect_certificate(result["data"]["signed_key"], ca, key)
    status, result = bao.request(scope, "POST", SIGN, {**request, "valid_principals": "pilot,root"}, token)
    lab.expect(status, 400, scope + " unauthorized SSH principal")
    if not any("not a valid value for valid_principals" in err for err in result.get("errors", [])):
        raise RuntimeError("SSH request failed for a reason other than principal restrictions")


def codes(bao, scope, token):
    status, result = bao.request(scope, "GET", CODE, token=token)
    lab.expect(status, 200, scope + " read code")
    code = result["data"]["code"]
    if not re.fullmatch(r"[0-9]{8}", code):
        raise RuntimeError("unexpected code format")
    invalid = str((int(code[0]) + 1) % 10) + code[1:]
    for value, expected in ((invalid, False), (code, True)):
        status, result = bao.request(scope, "POST", CODE, {"code": value}, token)
        lab.expect(status, 200, scope + " validate code")
        if result["data"]["valid"] is not expected:
            raise RuntimeError("unexpected TOTP validation result")
    status, result = bao.request(scope, "POST", CODE, {"code": code}, token)
    lab.expect(status, 400, scope + " reject replay")
    if not any("code already used" in err for err in result.get("errors", [])):
        raise RuntimeError("TOTP request failed for a reason other than replay")


def test():
    cas = {t: json.loads(lab.kube("-n", lab.NAMESPACE, "get", "sshcas.secrets.obco.dev",
                                  "falcon-" + t, "-o", "json"))["status"]["publicKey"] for t in SCOPES}
    if len({ca.split()[1] for ca in cas.values()}) != len(SCOPES):
        raise RuntimeError("SSH trust roots must differ across tenants")
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        for scope, foreign in zip(SCOPES, reversed(SCOPES)):
            jwt = lab.kube("-n", lab.NAMESPACE, "create", "token", "falcon-" + scope,
                           "--audience=openbao", "--duration=10m").strip()
            login = {"role": "pilot", "jwt": jwt}
            lab.expect(bao.request(foreign, "POST", "auth/falcon/login", login)[0], 403, "foreign login")
            status, result = bao.request(scope, "POST", "auth/falcon/login", login)
            lab.expect(status, 200, scope + " Kubernetes login")
            token = result["auth"]["client_token"]
            try:
                lab.expect(bao.request(scope, "GET", "falcon-totp/keys/pilot", token=token)[0], 403, "key access")
                lab.expect(bao.request(foreign, "GET", CODE, token=token)[0], 403, "foreign code read")
                sign(bao, scope, token, cas[scope])
                codes(bao, scope, token)
            finally:
                lab.expect(bao.request(scope, "POST", "auth/token/revoke-self", {}, token)[0], 204, "revoke session")
            print(f"{scope}: SSH client and CA verified, disallowed principal, TOTP replay and foreign access denied")
