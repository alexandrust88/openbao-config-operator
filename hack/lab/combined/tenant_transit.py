"""Use identical transit paths in each tenant to check key isolation."""
import base64
import copy
import json
import os
import subprocess

import identity


def setup():
    source = identity.ROOT / "examples/kind/combined/transit/workload.yaml"
    yq = os.environ.get("YQ") or identity.ROOT / "bin/yq"
    templates = json.loads(subprocess.check_output([yq, "ea", "-o=json", "[.]", source]))
    objects = []
    for tenant in identity.TENANTS:
        for item in copy.deepcopy(templates):
            item["metadata"].update(name="team-transit-" + tenant, namespace=identity.NAMESPACE)
            spec = item["spec"]
            spec["connectionRef"]["name"] = identity.CONNECTION
            if tenant != "root":
                spec["openbaoNamespace"] = "lab-" + tenant
            objects.append(item)
    for kind in ("SecretsMount", "TransitKeyConfig", "TransitKey"):
        group = [obj for obj in objects if obj["kind"] == kind]
        if len(group) != len(identity.TENANTS):
            raise RuntimeError(f"incomplete combined transit manifests for {kind}")
        identity.apply(group)
        identity.wait_ready(group)


def set_floor(tenant, version):
    updated = identity.kube("-n", identity.NAMESPACE, "patch", "transitkey", "team-transit-" + tenant,
                            "--type=merge", "-p", json.dumps({"spec": {"minDecryptionVersion": version}}),
                            "-o", "json")
    identity.wait_ready([json.loads(updated)])


def exercise(bao, tenant, token, cert):
    def call(path, body=None, expected=200):
        method = "GET" if body is None else "POST"
        status, response = bao.request(tenant, method, "team-transit/" + path, body, token)
        identity.expect(status, expected, tenant + " transit " + path)
        return response.get("data")

    key = call("keys/workload")
    if key["type"] != "aes256-gcm96" or key["exportable"] or key["allow_plaintext_backup"] or key["deletion_allowed"]:
        raise RuntimeError("unexpected workload key protections")
    call("export/encryption-key/workload", expected=403)
    call("keys/workload/config", {"deletion_allowed": False}, expected=403)

    # Version 1 exists in every tenant even after a partially completed rerun.
    plaintext = base64.b64encode(cert.encode()).decode()
    encrypted = call("encrypt/workload", {"plaintext": plaintext, "key_version": 1})
    original = encrypted["ciphertext"]
    if encrypted["key_version"] != 1:
        raise RuntimeError("unexpected initial key version")
    next_version = key["latest_version"] + 1
    rotated = call("keys/workload/rotate", {})
    if rotated["latest_version"] != next_version:
        raise RuntimeError("transit rotation did not advance by one version")
    wrapped = call("rewrap/workload", {"ciphertext": original})
    if wrapped["key_version"] != next_version or wrapped["ciphertext"] == original:
        raise RuntimeError("rewrap did not use the rotated key")
    for value in (original, wrapped["ciphertext"]):
        if call("decrypt/workload", {"ciphertext": value})["plaintext"] != plaintext:
            raise RuntimeError("transit failed to recover the certificate")
    try:
        set_floor(tenant, next_version)
        if call("keys/workload")["min_decryption_version"] != next_version:
            raise RuntimeError("operator did not apply the tenant key version floor")
        batch = call("decrypt/workload", {
            "partial_failure_response_code": 207,
            "batch_input": [{"reference": "falcon-alpha", "ciphertext": original},
                            {"reference": "falcon-gamma", "ciphertext": wrapped["ciphertext"]}],
        }, expected=207)
        retired, current = batch["batch_results"]
        if (retired["reference"] != "falcon-alpha" or retired.get("plaintext") or
                retired.get("error") != "ciphertext or signature version is disallowed by policy (too old)"):
            raise RuntimeError("expected only a key version rejection for the original certificate")
        if current["reference"] != "falcon-gamma" or current.get("error") or current["plaintext"] != plaintext:
            raise RuntimeError("mixed decrypt batch lost the rewrapped certificate")
    finally:
        set_floor(tenant, 1)
    if call("decrypt/workload", {"ciphertext": original})["plaintext"] != plaintext:
        raise RuntimeError("restoring the version floor did not recover the original certificate")
    return original


def verify_isolation(bao, tenant, token, ciphertext):
    status, body = bao.request(tenant, "POST", "team-transit/decrypt/workload", {"ciphertext": ciphertext}, token)
    identity.expect(status, 400, tenant + " transit foreign ciphertext")
    if not any("message authentication failed" in error for error in body.get("errors", [])):
        raise RuntimeError("expected an authenticated decryption failure for the foreign key")
