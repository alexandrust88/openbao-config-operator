"""Verify the Flux-managed certificate login policy with disposable client identities."""
import base64
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import urllib.request

import identity as lab

SCOPES = ("root", "cirrus")
_workspace = None


def issue(directory, scope):
    directory.mkdir(mode=0o700)

    def openssl(*args):
        return subprocess.run(["openssl", *args], cwd=directory, check=True, timeout=20,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "1", "-subj", "/CN=" + scope,
            "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    for serial, name in enumerate(("pilot", "retired", "wrong-san"), 1):
        dns = "other" if name == "wrong-san" else "pilot"
        (directory / "client.ext").write_text(
            f"basicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\nsubjectAltName=DNS:{dns}.example.test\n")
        openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-subj",
                "/CN=pilot", "-keyout", name + ".key", "-out", "client.csr")
        openssl("x509", "-req", "-in", "client.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                "-set_serial", str(serial), "-days", "1", "-extfile", "client.ext", "-out", name + ".crt")
    (directory / "index").write_text("")
    (directory / "ca.conf").write_text(
        "[ca]\ndefault_ca=issuer\n[issuer]\ndatabase=index\ndefault_md=sha256\ndefault_crl_days=1\n"
        "certificate=ca.crt\nprivate_key=ca.key\n")
    openssl("ca", "-config", "ca.conf", "-revoke", "retired.crt")
    openssl("ca", "-config", "ca.conf", "-gencrl", "-out", "retired.crl")
    public = {}
    for kind, cmd, filename in (("ca", "x509", "ca.crt"), ("crl", "crl", "retired.crl")):
        der = openssl(cmd, "-in", filename, "-outform", "DER")
        public[f"comet_{scope}_{kind}"] = base64.b64encode(der).decode("ascii")
    return public


def prepare():
    global _workspace
    work = lab.ROOT / ".tmp"
    work.mkdir(exist_ok=True)
    _workspace = tempfile.TemporaryDirectory(prefix="cert-auth-", dir=work)
    data = {}
    for scope in SCOPES:
        data.update(issue(Path(_workspace.name) / scope, scope))
    lab.apply([lab.obj("ConfigMap", "lab-cert-public", "flux-system", data=data)])


def cleanup():
    global _workspace
    if _workspace:
        _workspace.cleanup()
        _workspace = None


class Client(lab.Bao):
    def __init__(self, port, ca, issuer, name):
        tls = ssl.create_default_context(cadata=ca)
        directory = Path(_workspace.name) / issuer
        tls.load_cert_chain(directory / (name + ".crt"), directory / (name + ".key"))
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), lab.NoBaoRedirect(),
                                                  urllib.request.HTTPSHandler(context=tls))
        self.base = f"https://127.0.0.1:{port}/v1/"


def verify(client, scope, allowed):
    status, result = client.request(scope, "POST", "auth/comet/login", {"name": "pilot"})
    if not allowed:
        messages = ("invalid certificate or no client certificate supplied", "no chain matching all constraints")
        if (status not in (400, 403) or result.get("auth")
                or not any(msg.startswith(messages) for msg in result.get("errors", []))):
            raise RuntimeError(f"{scope}: expected certificate rejection, got HTTP {status}")
        return
    lab.expect(status, 200, scope + " certificate login")
    auth = result["auth"]
    token = auth["client_token"]
    try:
        if auth["metadata"]["cert_name"] != "pilot" or set(auth["policies"]) != {"comet-read"}:
            raise RuntimeError("unexpected certificate role or policies")
        for policy, expected in (("comet-read", 200), ("default", 403)):
            code, _ = client.request(scope, "GET", "sys/policies/acl/" + policy, token=token)
            lab.expect(code, expected, scope + " policy read")
    finally:
        code, _ = client.request(scope, "POST", "auth/token/revoke-self", {}, token)
        lab.expect(code, 204, "revoke certificate login")


def test():
    ca = json.loads(lab.kube("-n", "openbao", "get", "configmap", "openbao-ca", "-o", "json"))["data"]["ca.crt"]
    with lab.forward("openbao", "openbao-active", 8200) as port:
        for scope in SCOPES:
            obj = json.loads(lab.kube("-n", lab.NAMESPACE, "get", "certauthcrls.auth.obco.dev",
                                      "comet-cert-" + scope, "-o", "json"))
            crl = Path(_workspace.name) / scope / "retired.crl"
            der = base64.b64decode("".join(crl.read_text().splitlines()[1:-1]), validate=True)
            if (obj["status"]["appliedCRLSHA256"] != hashlib.sha256(der).hexdigest()
                    or obj["status"]["appliedCRLGeneration"] != obj["metadata"]["generation"]):
                raise RuntimeError("operator has not acknowledged the current CRL")
            for issuer in SCOPES:
                verify(Client(port, ca, issuer, "pilot"), scope, issuer == scope)
            for name in ("retired", "wrong-san"):
                verify(Client(port, ca, scope, name), scope, False)
            print(f"{scope}: permitted client and ACLs verified, foreign CA, revoked serial and wrong SAN denied")
