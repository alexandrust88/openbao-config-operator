#!/usr/bin/env python3
"""NetHSM compatibility profile for disposable GitHub Actions clusters."""

import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hsm"))
import exercise
import provider as hsm

# renovate: datasource=docker depName=docker.io/nitrokey/nethsm
IMAGE = "docker.io/nitrokey/nethsm:testing@sha256:23462d5342346872b3b5a8b09d140daf3a51f89ddfcdc3635f00e6d3afdcc85d"
NAMESPACE = "obco-lab-nethsm"
LIBRARY = "/usr/lib/nitrokey/libnethsm_pkcs11.so"

KEY_MECHANISMS = {
    "hsmencryption": ["RSA_Decryption_OAEP_SHA256"],
    "hsmsigning": ["RSA_Signature_PKCS1", "RSA_Signature_PSS_SHA256"],
}


def deploy():
    lab.apply([
        lab.obj("Namespace", NAMESPACE, namespace=None),
        lab.obj("Deployment", "nethsm", namespace=NAMESPACE, api="apps/v1", spec={
            "replicas": 1, "selector": {"matchLabels": {"app": "nethsm"}},
            "template": {"metadata": {"labels": {"app": "nethsm"}}, "spec": {
                "automountServiceAccountToken": False,
                "containers": [
                    {"name": "nethsm", "image": IMAGE,
                     "ports": [{"containerPort": 8443}],
                     "readinessProbe": {"tcpSocket": {"port": 8443}},
                     "resources": {"requests": {"cpu": "100m", "memory": "256Mi"},
                                   "limits": {"cpu": "2", "memory": "1Gi"}},
                     "volumeMounts": [{"name": "state", "mountPath": "/data"}]},
                    {"name": "trust", "image": os.environ["LAB_HSM_IMAGE"],
                     "imagePullPolicy": "Never", "command": ["sleep", "infinity"],
                     "securityContext": {"allowPrivilegeEscalation": False,
                                         "capabilities": {"drop": ["ALL"]}}}],
                "volumes": [{"name": "state", "emptyDir": {"medium": "Memory"}}]}}}),
        lab.obj("Service", "nethsm", namespace=NAMESPACE,
                spec={"selector": {"app": "nethsm"}, "ports": [{"port": 8443, "targetPort": 8443}]})])
    lab.kube("-n", NAMESPACE, "rollout", "status", "deployment/nethsm", "--timeout=180s")
    # Bootstrap the certificate through Kubernetes' authenticated channel, before sending credentials.
    output = lab.kube("-n", NAMESPACE, "exec", "deployment/nethsm", "-c", "trust", "--",
                      "sh", "-c", "openssl s_client -connect 127.0.0.1:8443 -showcerts </dev/null 2>/dev/null")
    begin = output.index("-----BEGIN CERTIFICATE-----")
    end = output.index("-----END CERTIFICATE-----", begin) + len("-----END CERTIFICATE-----")
    return output[begin:end]


class APIError(RuntimeError):
    def __init__(self, method, path, status):
        self.status = status
        super().__init__(f"NetHSM {method} {path}: HTTP {status}")


class Client:
    def __init__(self, port, certificate, admin):
        context = ssl.create_default_context(cadata=certificate)
        # The factory certificate has no localhost SAN; its exact certificate is trusted out of band.
        context.check_hostname = False
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  lab.NoBaoRedirect(),
                                                  urllib.request.HTTPSHandler(context=context))
        self.url = f"https://127.0.0.1:{port}/api/v1/"
        self.auth = base64.b64encode(("admin:" + admin).encode()).decode()

    def request(self, method, path, payload=None, authenticated=True):
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Basic " + self.auth
        request = urllib.request.Request(self.url + path, method=method, headers=headers,
                                         data=json.dumps(payload).encode() if payload is not None else None)
        try:
            with self.opener.open(request, timeout=45) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            error.close()
            raise APIError(method, path, error.code) from None


def check_operator(port, certificate, pin):
    for password, accepted in ((pin, True), (secrets.token_urlsafe(32), False)):
        client = Client(port, certificate, "")
        client.auth = base64.b64encode(("operator:" + password).encode()).decode()
        try:
            payload = client.request("GET", "keys")
        except APIError as error:
            if accepted or error.status not in (401, 403):
                raise
        else:
            if not accepted:
                raise exercise.HarnessError("NetHSM accepted an incorrect operator password")
            keys = json.loads(payload)
            if not isinstance(keys, list) or not KEY_MECHANISMS.keys() <= {
                key.get("id") for key in keys if isinstance(key, dict)
            }:
                raise exercise.HarnessError("NetHSM operator cannot see both provisioned keys")


def prepare(client):
    pin = secrets.token_urlsafe(32)
    client.request("POST", "provision", {
        "unlockPassphrase": secrets.token_urlsafe(32),
        "adminPassphrase": base64.b64decode(client.auth).decode().split(":", 1)[1],
        "systemTime": datetime.datetime.now(datetime.timezone.utc).isoformat()}, authenticated=False)
    client.request("PUT", "users/operator", {"realName": "CI operator", "role": "Operator", "passphrase": pin})
    for key, mechanisms in KEY_MECHANISMS.items():
        client.request("POST", "keys/generate", {"id": key, "type": "RSA", "length": 2048,
                                                  "mechanisms": mechanisms})
    public = client.request("GET", "keys/hsmsigning/public.pem")
    result = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"], input=public,
                            capture_output=True, check=True)
    return pin, result.stdout


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("NetHSM profile is restricted to GitHub Actions")
    exercise.STAGE = "NetHSM deployment and certificate bootstrap"
    certificate = deploy()
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest()
    admin = secrets.token_urlsafe(32)
    with lab.forward(NAMESPACE, "nethsm", 8443) as port:
        client = Client(port, certificate, admin)
        exercise.STAGE = "NetHSM provisioning and key generation"
        pin, public = prepare(client)
        exercise.STAGE = "NetHSM operator credential checks"
        check_operator(port, certificate, pin)
        exercise.STAGE = "OpenBao PKCS#11 plugin rollout"
        # NetHSM login is session-local. OpenBao looks up keys in fresh sessions.
        config = {"log_level": "Error", "disable_thread_pool": True, "slots": [{
            "label": "NetHSM", "operator": {"username": "operator", "password": pin},
            "instances": [{"url": f"https://nethsm.{NAMESPACE}.svc:8443/api/v1",
                           "sha256_fingerprints": [fingerprint]}], "timeout_seconds": 10}]}
        secret = lab.secret("nethsm-client", "openbao", {"p11nethsm.conf": json.dumps(config)})
        secret["immutable"] = True
        lab.kube("create", "-f", "-", data=json.dumps(secret))
        hsm.rollout(os.environ["LAB_HSM_IMAGE"], "nethsm", LIBRARY,
                    ["P11NETHSM_CONFIG_FILE=/etc/nethsm/p11nethsm.conf"],
                    secret_mount=("nethsm-client", "/etc/nethsm"))

        def provider_check():
            for key in KEY_MECHANISMS:
                client.request("GET", "keys/" + key)

        def restart():
            hsm.restart_bao()

        exercise.run("nethsm", {"plugin": "pkcs11", "lib": "nethsm", "token_label": "NetHSM", "pin": pin},
                     public, restart, provider_check,
                     mappings={"aes": {"label": "hsmencryption", "mechanism": "CKM_RSA_PKCS_OAEP",
                                       "rsa_oaep_hash": "sha256"},
                               "signing": {"label": "hsmsigning", "mechanism": "CKM_RSA_PKCS_PSS"}},
                     signing_options={"signature_algorithm": "pss"})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, (exercise.HarnessError, APIError)) else type(error).__name__
        print(f"NetHSM compatibility profile failed during {exercise.STAGE}: {detail}; provider/API payloads withheld", file=sys.stderr)
        sys.exit(1)
