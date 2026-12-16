"""Verify audit delivery inside the disposable kind pod. No record leaves the pod."""
import copy
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab

SOURCE = lab.ROOT / "examples/kind/audit"
RESOURCE = "audits.sys.obco.dev"
MODE = "0600"
# stdin carries only the expected canary, digest, path and request IDs.
CHECK = r'''
NR == 1 {
    marker = $1
    hash = $2
    path = "\"path\":\"" $3 "\""
    writeID = "\"id\":\"" $4 "\""
    readID = "\"id\":\"" $5 "\""
    enabled = $6
    next
}
index($0, marker) { leaked = 1 }
index($0, path) {
    request = index($0, "\"type\":\"request\"")
    response = index($0, "\"type\":\"response\"")
    hashed = index($0, "\"probe\":\"" hash "\"")
    if (index($0, writeID)) {
        seen++
        if (request && hashed) wrote++
        if (response) writeAck++
    }
    if (index($0, readID)) {
        seen++
        if (request) readReq++
        if (response && hashed) received++
    }
}
END {
    ok = enabled ? (wrote && writeAck && readReq && received) : (seen == 0)
    exit (leaked || !ok || NR < 2)
}
'''


def manifests():
    files = [SOURCE / "simple/file.yaml", SOURCE / "advanced/guarded.yaml"]
    yq = os.environ.get("YQ") or lab.ROOT / "bin/yq"
    objects = json.loads(subprocess.check_output([yq, "ea", "-o=json", "[.]", *files]))
    for obj in objects:
        obj["metadata"]["namespace"] = lab.NAMESPACE
        obj["spec"]["connectionRef"]["name"] = lab.CONNECTION
    return objects


def name(obj):
    return obj["spec"].get("path", obj["metadata"]["name"])


def preflight(simple):
    invalid = copy.deepcopy(simple)
    invalid["spec"]["openbaoNamespace"] = "team-a"
    try:
        lab.kube("create", "--dry-run=server", "-f", "-", data=json.dumps(invalid))
    except lab.KubectlError as error:
        if "Audit exists only in the root namespace" in error.stderr:
            return
        raise
    raise RuntimeError("child audit device passed admission")


def check_device(obj, entry, execute):
    spec = obj["spec"]
    if (not entry or entry["type"] != "file" or entry["local"] != spec.get("local", False)
            or entry.get("description", "") != spec.get("description", "")
            or entry["options"] != {**spec["options"], "mode": MODE}):
        raise RuntimeError("unexpected audit device settings")
    mode = lab.kube(*execute, "stat", "-c", "%a", spec["options"]["file_path"]).strip()
    if mode != MODE.lstrip("0"):
        raise RuntimeError("unexpected audit log permissions")


def guarded_delete(obj):
    target = ("-n", lab.NAMESPACE)
    resource = RESOURCE + "/" + obj["metadata"]["name"]
    lab.kube(*target, "delete", resource, "--wait=false")
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        status = json.loads(lab.kube(*target, "get", resource, "-o", "json")).get("status", {})
        if any(c["type"] == "Synced" and c["status"] == "False" and c.get("reason") == "DeleteGuarded"
               for c in status.get("conditions", [])):
            return
        time.sleep(1)
    raise RuntimeError("Audit deletion did not report DeleteGuarded")


def exercise(bao, token):
    def call(method, path, body=None):
        status, response = bao.request("root", method, path, body, token)
        lab.expect(status, 204 if method == "DELETE" else 200, "audit lab " + method)
        return response

    simple, advanced = manifests()
    devices = [simple, advanced]
    pod, = lab.kube("-n", "openbao", "get", "pods", "-l", "openbao-active=true", "-o", "name").split()
    execute = ("-n", "openbao", "exec", "-i", pod, "-c", "openbao", "--")
    lab.kube(*execute, "sh", "-ec", "command -v awk >/dev/null && test -w /tmp")
    preflight(simple)
    table = call("GET", "sys/audit")["data"]
    if any(name(obj) + "/" in table for obj in devices):
        raise RuntimeError("reserved audit path in use; start a fresh kind lab")

    def verify_devices(enabled):
        table = call("GET", "sys/audit")["data"]
        for obj in devices:
            entry = table.get(name(obj) + "/")
            if obj not in enabled:
                if entry is not None:
                    raise RuntimeError("disabled audit device still registered")
                continue
            check_device(obj, entry, execute)

    def probe(enabled):
        verify_devices(enabled)
        marker = secrets.token_hex(24)
        hashes = {name(obj): call("POST", "sys/audit-hash/" + name(obj), {"input": marker})["data"]["hash"]
                  for obj in enabled}
        if len(set(hashes.values())) != len(enabled) or not all(v.startswith("hmac-sha256:") for v in hashes.values()):
            raise RuntimeError("expected independent audit device HMACs")
        key = "lab-audit-" + secrets.token_hex(8)
        path = "secret/data/" + key
        write = call("POST", path, {"options": {"cas": 0}, "data": {"probe": marker}})
        try:
            read = call("GET", path)
            if read["data"]["data"]["probe"] != marker:
                raise RuntimeError("audit probe KV round trip failed")
            for obj in devices:
                params = [marker, hashes.get(name(obj), "-"), path, write["request_id"], read["request_id"],
                          str(int(obj in enabled))]
                try:
                    lab.kube(*execute, "awk", CHECK, "-", obj["spec"]["options"]["file_path"],
                             data=" ".join(params) + "\n")
                except lab.KubectlError:
                    raise RuntimeError("audit delivery or privacy check failed for " + name(obj)) from None
        finally:
            call("DELETE", "secret/metadata/" + key)

    secret = lab.secret("lab-audit-format", lab.NAMESPACE, {"mode": MODE})
    lab.kube("create", "-f", "-", data=json.dumps(secret))
    lab.apply(devices)
    lab.wait_ready(devices)
    probe(devices)
    print("Both devices correlated KV requests and responses with independent HMACs")
    lab.kube("-n", lab.NAMESPACE, "delete", RESOURCE, simple["metadata"]["name"], "--timeout=90s")
    guarded_delete(advanced)
    probe(devices)
    print("Orphaned and deletion-guarded devices still deliver")
    resource = RESOURCE + "/" + advanced["metadata"]["name"]
    lab.kube("-n", lab.NAMESPACE, "annotate", resource, "obco.dev/allow-destructive-delete=true")
    lab.kube("-n", lab.NAMESPACE, "wait", "--for=delete", resource, "--timeout=90s")
    probe([simple])
    print("Approved Delete stopped delivery while the orphan remained active")
    call("DELETE", "sys/audit/" + name(simple))
    verify_devices([])
    lab.kube("-n", lab.NAMESPACE, "delete", "secret", secret["metadata"]["name"])


if __name__ == "__main__":
    try:
        token = lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"]
        with lab.forward("openbao", "openbao-active", 8200) as port:
            exercise(lab.Bao(port), token)
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        raise SystemExit("audit lab failed; response details withheld") from None
