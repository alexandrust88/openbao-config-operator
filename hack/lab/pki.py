#!/usr/bin/env python3
"""Exercise cert-manager issuance through operator-managed OpenBao PKI and Kubernetes auth."""
import base64
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from bootstrap import apply, connection, kubectl, namespace
from identity import NoBaoRedirect

TENANTS = {"root": "", "child": "lab-pki", "child2": "lab-pki-2"}
APP_NAMESPACE = "obco-lab-pki"
BAO_NAMESPACE = "lab-pki"
PREFIX = ""


def select_tenant(tenant):
    global APP_NAMESPACE, BAO_NAMESPACE, PREFIX
    APP_NAMESPACE = "obco-lab-pki-" + tenant
    BAO_NAMESPACE = TENANTS[tenant]
    PREFIX = tenant + "-"


def service_host(app_namespace):
    return "service." + app_namespace + ".svc"


LABEL = {"lab.obco.dev/profile": "pki"}


def resource(group, kind, name, spec):
    spec = json.loads(json.dumps(spec))
    def references(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("issuerRef", "keyRef", "policyRefs"):
                    for ref in child if isinstance(child, list) else [child]:
                        ref["name"] = PREFIX + ref["name"]
                else:
                    references(child)
        elif isinstance(value, list):
            for child in value:
                references(child)
    references(spec)
    full_spec = {"connectionRef": {"name": connection}, "openbaoNamespace": BAO_NAMESPACE,
                 "creationPolicy": "CreateOrAdopt", "deletionPolicy": "Orphan", **spec}
    if not full_spec["openbaoNamespace"]:
        del full_spec["openbaoNamespace"]
    apply({"apiVersion": group + ".obco.dev/v1alpha1", "kind": kind,
           "metadata": {"name": PREFIX + name, "namespace": namespace, "labels": LABEL},
           "spec": full_spec})


def wait_ready(kind, name, ns=namespace):
    if ns == namespace:
        name = PREFIX + name
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        obj = json.loads(kubectl("-n", ns, "get", kind, name, "-o", "json"))
        conditions = obj.get("status", {}).get("conditions", [])
        ready = [c for c in conditions if c["type"] == "Ready"]
        current = all(c["status"] == "True" and c.get("observedGeneration") == obj["metadata"]["generation"]
                      for c in conditions if c["type"] in ("Ready", "Synced"))
        if ready and ready[0]["status"] == "True" and current:
            return
        time.sleep(2)
    raise RuntimeError(f"{kind}/{name} did not become Ready for its current generation")


def up():
    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": APP_NAMESPACE}})
    if BAO_NAMESPACE:
        resource("sys", "BaoNamespace", "lab-pki", {"openbaoNamespace": "", "name": BAO_NAMESPACE})
        wait_ready("baonamespace", "lab-pki")
    for name in ("root", "intermediate"):
        resource("sys", "SecretsMount", "pki-" + name,
                 {"path": "pki-" + name, "type": "pki", "maxLeaseTTL": "8760h"})
        wait_ready("secretsmount", "pki-" + name)
    resource("secrets", "PKIIssuer", "pki-root", {
        "mountPath": "pki-root", "name": "lab-root", "type": "root",
        "key": {"source": "internal", "type": "ec", "bits": 256},
        "certificate": {"commonName": "OBCO disposable lab root", "ttl": "8760h", "maxPathLength": 1}})
    wait_ready("pkiissuer", "pki-root")
    resource("secrets", "PKIIssuer", "pki-intermediate", {
        "mountPath": "pki-intermediate", "name": "lab-intermediate", "type": "intermediate",
        "key": {"source": "internal", "type": "ec", "bits": 256},
        "certificate": {"commonName": "OBCO disposable lab intermediate", "ttl": "720h", "maxPathLength": 0},
        "signer": {"issuerRef": {"name": "pki-root"}}})
    wait_ready("pkiissuer", "pki-intermediate")
    resource("secrets", "PKIRole", "pki-localhost", {
        "mountPath": "pki-intermediate", "name": "localhost",
        "issuer": {"issuerRef": {"name": "pki-intermediate"}},
        "allowedDomains": ["localhost", "app.localhost", service_host(APP_NAMESPACE)], "allowLocalhost": True,
        "allowBareDomains": True, "allowSubdomains": False,
        "allowIPSANs": False, "allowWildcardCertificates": False,
        "keyType": "ec", "keyBits": 256, "maxTTL": "24h", "ttl": "1h"})
    resource("sys", "AuthMount", "pki-kubernetes", {"path": "cert-manager", "type": "kubernetes"})
    wait_ready("authmount", "pki-kubernetes")
    resource("auth", "KubernetesAuthConfig", "pki-kubernetes", {
        "mountPath": "cert-manager", "kubernetesHost": "https://kubernetes.default.svc:443"})
    resource("sys", "ACLPolicy", "pki-sign", {"name": "cert-manager-sign",
        "policy": 'path "pki-intermediate/sign/localhost" { capabilities = ["update"] }'})
    resource("auth", "KubernetesAuthRole", "pki-cert-manager", {
        "mountPath": "cert-manager", "name": "cert-manager",
        "boundServiceAccountNames": ["cert-manager-issuer"],
        "boundServiceAccountNamespaces": [APP_NAMESPACE],
        "audience": "vault://" + APP_NAMESPACE + "/openbao",
        "policyRefs": [{"name": "pki-sign"}], "tokenTTL": "5m", "tokenMaxTTL": "10m"})
    for kind, name in [("pkirole", "pki-localhost"), ("kubernetesauthconfig", "pki-kubernetes"),
                       ("aclpolicy.sys.obco.dev", "pki-sign"), ("kubernetesauthrole", "pki-cert-manager")]:
        wait_ready(kind, name)
    apply({"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "cert-manager-issuer", "namespace": APP_NAMESPACE}})
    apply({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": {"name": "issuer-token", "namespace": APP_NAMESPACE},
           "rules": [{"apiGroups": [""], "resources": ["serviceaccounts/token"], "resourceNames": ["cert-manager-issuer"], "verbs": ["create"]}]})
    apply({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding", "metadata": {"name": "issuer-token", "namespace": APP_NAMESPACE},
           "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "issuer-token"},
           "subjects": [{"kind": "ServiceAccount", "name": "cert-manager", "namespace": "cert-manager"}]})
    ca = json.loads(kubectl("-n", "openbao", "get", "configmap", "openbao-ca", "-o", "json"))["data"]["ca.crt"]
    apply({"apiVersion": "cert-manager.io/v1", "kind": "Issuer", "metadata": {"name": "openbao", "namespace": APP_NAMESPACE}, "spec": {"vault": {
        "server": "https://openbao-active.openbao.svc:8200", "namespace": BAO_NAMESPACE,
        "path": "pki-intermediate/sign/localhost", "caBundle": base64.b64encode(ca.encode()).decode(),
        "auth": {"kubernetes": {"mountPath": "/v1/auth/cert-manager", "role": "cert-manager",
                                 "serviceAccountRef": {"name": "cert-manager-issuer"}}}}}})
    wait_ready("issuer", "openbao", APP_NAMESPACE)
    apply({"apiVersion": "cert-manager.io/v1", "kind": "Certificate", "metadata": {"name": "localhost", "namespace": APP_NAMESPACE}, "spec": {
        "secretName": "localhost-tls", "commonName": "localhost", "dnsNames": ["localhost", "app.localhost", service_host(APP_NAMESPACE)],
        "duration": "1h", "renewBefore": "20m", "privateKey": {"algorithm": "ECDSA", "size": 256, "rotationPolicy": "Always"},
        "issuerRef": {"name": "openbao"}}})
    wait_ready("certificate", "localhost", APP_NAMESPACE)
    print("PKI lab Ready: operator root/intermediate + cert-manager localhost certificate")


def get_tls():
    return json.loads(kubectl("-n", APP_NAMESPACE, "get", "secret", "localhost-tls", "-o", "json"))["data"]


def check_tls(data, expected_root, expected_intermediate, extra_hosts=()):
    with tempfile.TemporaryDirectory(prefix="obco-pki-") as tmp:
        files = {key: base64.b64decode(data[key]) for key in ("tls.crt", "tls.key")}
        _, separator, delivered_chain = files["tls.crt"].partition(b"-----END CERTIFICATE-----")
        if not separator or b"-----BEGIN CERTIFICATE-----" not in delivered_chain:
            raise RuntimeError("Delivered TLS certificate bundle is missing its intermediate")
        files["delivered-chain.crt"] = delivered_chain
        files.update({"root.crt": expected_root, "intermediate.crt": expected_intermediate})
        for name, contents in files.items():
            path = os.path.join(tmp, name)
            with open(path, "wb") as stream:
                stream.write(contents)
            os.chmod(path, 0o600)
        # Only the expected issuers are trusted; the returned Secret's CA/bundle cannot select its own authority.
        subprocess.run(["openssl", "x509", "-in", tmp + "/tls.crt", "-out", tmp + "/leaf.crt"], check=True)
        subprocess.run(["openssl", "verify", "-CAfile", tmp + "/root.crt", "-no-CApath",
                        tmp + "/intermediate.crt"], check=True, stdout=subprocess.DEVNULL)
        for host in ("localhost", "app.localhost", *extra_hosts):
            subprocess.run(["openssl", "verify", "-CAfile", tmp + "/root.crt", "-no-CApath",
                            "-untrusted", tmp + "/delivered-chain.crt", "-verify_hostname", host,
                            tmp + "/leaf.crt"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["openssl", "verify", "-partial_chain", "-trusted", tmp + "/intermediate.crt",
                        "-no-CAfile", "-no-CApath", tmp + "/leaf.crt"], check=True, stdout=subprocess.DEVNULL)
        cert_key = subprocess.check_output(["openssl", "x509", "-in", tmp + "/leaf.crt", "-pubkey", "-noout"])
        private_key = subprocess.check_output(["openssl", "pkey", "-in", tmp + "/tls.key", "-pubout"])
        if cert_key != private_key:
            raise RuntimeError("Certificate and private key do not match")


def check_denied_request(csr, forbidden):
    obj = {"apiVersion": "cert-manager.io/v1", "kind": "CertificateRequest",
           "metadata": {"generateName": "foreign-dns-", "namespace": APP_NAMESPACE},
           "spec": {"issuerRef": {"name": "openbao"}, "duration": "1h",
                    "request": base64.b64encode(csr.encode()).decode()}}
    name = kubectl("create", "-f", "-", "-o", "name", data=obj).decode().strip()
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = json.loads(kubectl("-n", APP_NAMESPACE, "get", name, "-o", "json")).get("status", {})
            if status.get("certificate"):
                raise RuntimeError("cert-manager issued a foreign service DNS certificate")
            for condition in status.get("conditions", []):
                if condition["type"] == "Ready" and condition.get("reason") == "Failed":
                    message = condition.get("message", "")
                    if condition["status"] == "False" and forbidden in message and "not allowed by this role" in message:
                        return
                    raise RuntimeError("cert-manager failed without the expected DNS rejection")
            time.sleep(2)
        raise RuntimeError("cert-manager did not reject the foreign DNS request")
    finally:
        kubectl("-n", APP_NAMESPACE, "delete", name, "--timeout=30s")


def check_identity_boundaries(request, csr, token):
    def denied_login(name, audience, target):
        jwt = kubectl("-n", APP_NAMESPACE, "create", "token", name,
                      "--audience=" + audience, "--duration=10m").decode().strip()
        status, response = request("auth/cert-manager/login", {"role": "cert-manager", "jwt": jwt},
                                   target_namespace=target)
        if status not in (400, 403):
            unexpected = (response or {}).get("auth", {}).get("client_token")
            if unexpected:
                request("auth/token/revoke-self", {}, unexpected, target)
            raise RuntimeError(f"Unexpected ServiceAccount login response in {target or 'root'}: HTTP {status}")

    denied_login("cert-manager-issuer", "wrong-audience", BAO_NAMESPACE)
    denied_login("default", "vault://" + APP_NAMESPACE + "/openbao", BAO_NAMESPACE)
    for tenant, other in TENANTS.items():
        if other == BAO_NAMESPACE:
            continue
        status, _ = request("pki-intermediate/sign/localhost", {"csr": csr, "ttl": "1h"}, token, other)
        if status != 403:
            raise RuntimeError(f"Cross-tenant signing returned HTTP {status}, expected 403")
        # A token with the target issuer's correct audience must still fail its namespace binding.
        denied_login("cert-manager-issuer", f"vault://obco-lab-pki-{tenant}/openbao", other)


def test_permissions():
    jwt = kubectl("-n", APP_NAMESPACE, "create", "token", "cert-manager-issuer",
                  "--audience=vault://" + APP_NAMESPACE + "/openbao", "--duration=10m").decode().strip()
    ca = json.loads(kubectl("-n", "openbao", "get", "configmap", "openbao-ca", "-o", "json"))["data"]["ca.crt"]
    requests = json.loads(kubectl("-n", APP_NAMESPACE, "get", "certificaterequests", "-o", "json"))["items"]
    requests = [r for r in requests if any(o.get("name") == "localhost" for o in r["metadata"].get("ownerReferences", []))]
    if not requests:
        raise RuntimeError("No CertificateRequest exists for the localhost certificate")
    csr = base64.b64decode(requests[-1]["spec"]["request"]).decode()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    forward = subprocess.Popen(["kubectl", "--context", os.environ["LAB_CONTEXT"], "-n", "openbao",
                                "port-forward", "--address=127.0.0.1", "svc/openbao-active", f"{port}:8200"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                if forward.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("OpenBao port-forward failed") from None
                time.sleep(0.2)
        tls = ssl.create_default_context(cadata=ca)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoBaoRedirect(),
                                             urllib.request.HTTPSHandler(context=tls))
        expected_chain = []
        for name in ("pki-root", "pki-intermediate"):
            wait_ready("pkiissuer", name)
            issuer = json.loads(kubectl("-n", namespace, "get", "pkiissuer", PREFIX + name, "-o", "json"))
            issuer_id = issuer["status"].get("id")
            if not issuer_id or issuer["spec"].get("openbaoNamespace", "") != BAO_NAMESPACE:
                raise RuntimeError("Expected lab issuer identity is missing or in another namespace")
            path = issuer["spec"]["mountPath"] + "/issuer/" + urllib.parse.quote(issuer_id, safe="") + "/pem"
            req = urllib.request.Request(f"https://localhost:{port}/v1/" + path,
                                         headers={"X-Vault-Namespace": BAO_NAMESPACE})
            with opener.open(req, timeout=30) as response:
                expected_chain.append(response.read())

        def request(path, payload, token=None, target_namespace=BAO_NAMESPACE):
            headers = {"Content-Type": "application/json", "X-Vault-Namespace": target_namespace}
            if token:
                headers["X-Vault-Token"] = token
            req = urllib.request.Request(f"https://localhost:{port}/v1/" + path,
                                         data=json.dumps(payload).encode(), headers=headers)
            try:
                with opener.open(req, timeout=30) as response:
                    body = response.read()
                    return response.status, json.loads(body) if body else None
            except urllib.error.HTTPError as error:
                error.close()
                return error.code, None

        status, result = request("auth/cert-manager/login", {"role": "cert-manager", "jwt": jwt})
        if status != 200:
            raise RuntimeError(f"Issuer ServiceAccount login returned HTTP {status}")
        token = result["auth"]["client_token"]
        try:
            status, _ = request("pki-intermediate/sign/localhost", {"csr": csr, "ttl": "1h"}, token)
            if status != 200:
                raise RuntimeError(f"Allowed CSR signing returned HTTP {status}")
            check_identity_boundaries(request, csr, token)
            other = next(key for key, ns in TENANTS.items() if ns != BAO_NAMESPACE)
            forbidden = service_host("obco-lab-pki-" + other)
            with tempfile.TemporaryDirectory(prefix="obco-denied-csr-") as directory:
                denied_csr = subprocess.run(["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                                             "-nodes", "-keyout", directory + "/key", "-subj", "/CN=" + forbidden,
                                             "-addext", "subjectAltName=DNS:" + forbidden],
                                            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode()
                status, _ = request("pki-intermediate/sign/localhost", {"csr": denied_csr, "ttl": "1h"}, token)
                if status != 400:
                    raise RuntimeError(f"Disallowed certificate name returned HTTP {status}, expected 400")
            status, _ = request("sys/policies/acl/lab-forbidden", {"policy": 'path "*" { capabilities = ["deny"] }'}, token)
            if status != 403:
                raise RuntimeError(f"Issuer policy mutation returned HTTP {status}, expected 403")
            check_denied_request(denied_csr, forbidden)
            print("PASS: tenant-scoped signing, policy denial, audience and cross-tenant isolation")
        finally:
            status, _ = request("auth/token/revoke-self", {}, token)
            if status != 204:
                raise RuntimeError("Issuer test token cleanup failed")
        return expected_chain
    finally:
        forward.terminate()
        forward.wait(timeout=10)


def test():
    wait_ready("certificate", "localhost", APP_NAMESPACE)
    expected_root, expected_intermediate = test_permissions()
    original = get_tls()
    hosts = (service_host(APP_NAMESPACE),)
    check_tls(original, expected_root, expected_intermediate, hosts)
    certificate = json.loads(kubectl("-n", APP_NAMESPACE, "get", "certificate", "localhost", "-o", "json"))
    conditions = [c for c in certificate["status"].get("conditions", []) if c["type"] != "Issuing"]
    conditions.append({"type": "Issuing", "status": "True", "reason": "ManuallyTriggered",
                       "message": "CI renewal check", "lastTransitionTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    kubectl("-n", APP_NAMESPACE, "patch", "certificate", "localhost", "--subresource=status", "--type=merge",
            "-p", json.dumps({"status": {"conditions": conditions}}))
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        renewed = get_tls()
        if renewed["tls.crt"] != original["tls.crt"] and renewed["tls.key"] != original["tls.key"]:
            check_tls(renewed, expected_root, expected_intermediate, hosts)
            original = renewed
            break
        time.sleep(2)
    else:
        raise RuntimeError("Explicit renewal did not rotate certificate and key")
    print("PASS: explicit cert-manager renewal and private-key rotation")
    # Losing an application TLS Secret must trigger issuance and key rotation without exporting the CA key.
    kubectl("-n", APP_NAMESPACE, "delete", "secret", "localhost-tls")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        result = kubectl("-n", APP_NAMESPACE, "get", "secret", "localhost-tls", "--ignore-not-found", "-o", "json")
        if result.strip():
            replacement = json.loads(result)["data"]
            if replacement["tls.crt"] != original["tls.crt"] and replacement["tls.key"] != original["tls.key"]:
                check_tls(replacement, expected_root, expected_intermediate, hosts)
                wait_ready("certificate", "localhost", APP_NAMESPACE)
                print("PASS: localhost SANs, trust chain, matching key, and TLS Secret recovery with key rotation")
                return (expected_root, base64.b64decode(replacement["tls.crt"])), base64.b64decode(original["tls.crt"])
        time.sleep(2)
    raise RuntimeError("cert-manager did not replace the deleted TLS Secret within 180s")


def verify_tenant_trust(chains):
    if set(chains) != set(TENANTS):
        raise RuntimeError("Incomplete cert-manager trust matrix")
    with tempfile.TemporaryDirectory(prefix="obco-trust-") as directory:
        for tenant, (_, bundle) in chains.items():
            leaf, _, chain = bundle.partition(b"-----END CERTIFICATE-----")
            with open(directory + "/chain", "wb") as stream:
                stream.write(chain)
            for issuer, (ca, _) in chains.items():
                with open(directory + "/root", "wb") as stream:
                    stream.write(ca)
                result = subprocess.run(["openssl", "verify", "-no-CApath", "-CAfile", directory + "/root",
                                         "-untrusted", directory + "/chain", "-verify_hostname", "localhost"],
                                        input=leaf + b"-----END CERTIFICATE-----\n", capture_output=True)
                if (result.returncode == 0) != (tenant == issuer):
                    raise RuntimeError(f"Unexpected trust for {tenant} certificate against {issuer} root")


if __name__ == "__main__":
    chains, retired = {}, {}
    for tenant in TENANTS:
        select_tenant(tenant)
        if sys.argv[1] == "up":
            up()
        elif sys.argv[1] == "test":
            chains[tenant], retired[tenant] = test()
        else:
            raise SystemExit("Expected up or test")
    if sys.argv[1] == "test":
        verify_tenant_trust(chains)
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "pki"))
        from scenarios import test_examples
        from protocols import test_protocols
        test_examples()
        test_protocols(chains, retired)
