"""Check RADIUS users, fallback ACLs and explicit directory rejection across two mounts."""

from pathlib import Path
import secrets

import identity as lab
from databases.provider_utils import PYTHON_IMAGE

NAMESPACE = "obco-lab-radius"
SCOPES = ("root", "vega")
LOGIN = "auth/radar/login"
PROTECTED = "sys/policies/acl/radar-captain"


def prepare():
    digest = (lab.ROOT / ".tmp/lab/plugins/radius.sha256").read_text().strip()
    plugin = lab.obj("Plugin", "lab-auth-radius", api="sys.obco.dev/v1alpha1", spec={
        "connectionRef": {"name": lab.CONNECTION}, "type": "auth", "name": "lab-auth-radius",
        "command": "openbao-plugin-auth-radius", "version": "v0.2.0", "sha256": digest, "deletionPolicy": "Orphan"})
    shared = secrets.token_hex(32)
    users = {"pilot-" + scope: secrets.token_hex(8) for scope in SCOPES}
    lab.apply([lab.obj("Namespace", NAMESPACE, namespace="")])
    lab.apply([lab.secret("radar-key", lab.NAMESPACE, {"shared": shared}),
               lab.secret("directory", NAMESPACE, {"shared": shared, **users})])
    labels = {"app": "radar"}
    server = Path(__file__).with_name("radius_server.py").read_text()
    container = {
        "name": "radar", "image": PYTHON_IMAGE, "command": ["python", "-B", "/app/server.py"],
        "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False,
                            "capabilities": {"drop": ["ALL"]}},
        "resources": {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": {"memory": "64Mi"}},
        "volumeMounts": [{"name": name, "mountPath": "/" + name, "readOnly": True} for name in ("inputs", "app")]}
    pod = lab.obj("Pod", "radar", NAMESPACE, spec={
        "automountServiceAccountToken": False, "containers": [container],
        "securityContext": {"runAsNonRoot": True, "runAsUser": 65532, "seccompProfile": {"type": "RuntimeDefault"}},
        "volumes": [{"name": "inputs", "secret": {"secretName": "directory"}},
                    {"name": "app", "configMap": {"name": "radar"}}]})
    pod["metadata"]["labels"] = labels
    lab.apply([plugin, lab.obj("ConfigMap", "radar", NAMESPACE, data={"server.py": server}), pod,
               lab.obj("Service", "radar", NAMESPACE,
                       spec={"selector": labels, "ports": [{"port": 1812, "protocol": "UDP"}]})])
    lab.kube("-n", NAMESPACE, "wait", "--for=condition=Ready", "pod/radar", "--timeout=180s")
    lab.wait_ready([plugin])


def exercise(bao, scope, users):
    for origin in SCOPES:
        mapped = origin == scope
        username = "pilot-" + origin
        code, result = bao.request(scope, "POST", LOGIN, {"username": username, "password": users[username]})
        lab.expect(code, 200, "RADIUS login")
        token = result["auth"]["client_token"]
        try:
            if result["auth"]["policies"] != ["radar-captain" if mapped else "radar-guest"]:
                raise RuntimeError("unexpected RADIUS policy")
            lab.expect(bao.request(scope, "GET", PROTECTED, token=token)[0], 200 if mapped else 403, "RADIUS ACL")
        finally:
            lab.expect(bao.request(scope, "POST", "auth/token/revoke-self", {}, token)[0], 204, "RADIUS revocation")
    code, result = bao.request(scope, "POST", LOGIN, {"username": "pilot-" + scope, "password": secrets.token_hex(8)})
    lab.expect(code, 400, "RADIUS negative login")
    if not any("access denied by the authentication server" in err for err in result.get("errors", [])):
        raise RuntimeError("expected RADIUS Access-Reject")


def test():
    users = lab.read_secret("directory", NAMESPACE)
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        for scope in SCOPES:
            exercise(bao, scope, users)


def cleanup():
    lab.kube("delete", "namespace", NAMESPACE, "--ignore-not-found", "--wait=false")
