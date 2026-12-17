"""Run a rootless FreeIPA fixture on the kind host and expose only LDAPS to kind."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab

# renovate: datasource=docker depName=quay.io/freeipa/freeipa-server
IMAGE = "quay.io/freeipa/freeipa-server:rocky-9@sha256:52060bfb25cb813271553aeb9e360f7aab113a8533197b672509a0748ebc6a14"
HOST = "ipa.demo.svc"
ROLES = ("admin", "subadmin", "namespace-admin", "developer")
PORT = 1636


def run(*args, data=None, timeout=60):
    # Podman and IPA diagnostics can include installation options and generated passwords.
    operation = f"{args[0]} {args[1]}"
    try:
        result = subprocess.run(args, input=data, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{operation} timed out") from None
    if result.returncode:
        categories = {
            "storage": r"no space left|disk quota exceeded",
            "rate limit": r"too many requests|toomanyrequests|status code 429",
            "port conflict": r"address already in use|port is already allocated",
            "permissions": r"permission denied|operation not permitted",
            "network": r"timeout|timed out|connection (reset|refused)|no such host|network is unreachable",
            "image": r"manifest unknown|image not known|digest mismatch|invalid reference",
            "registry": r"unauthorized|authentication required|status code 5[0-9]{2}",
            "cgroup": r"cgroup",
        }
        category = next((name for name, pattern in categories.items()
                         if re.search(pattern, result.stderr or "", re.IGNORECASE)), "unclassified")
        raise RuntimeError(f"{operation} failed (exit {result.returncode}, {category})")
    return result.stdout.strip()


def bridge(cluster):
    node = cluster + "-control-plane"
    lab.kube("get", "node", node, "-o", "name")
    gateway = run("docker", "inspect", "--format", "{{.NetworkSettings.Networks.kind.Gateway}}", node)
    address = ipaddress.IPv4Address(gateway)
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise RuntimeError("expected a private kind bridge address")
    return str(address)


def launch(name, gateway):
    return ["podman", "run", "--pull=never", "--detach", "--name", name, "--read-only", "--systemd=always",
            "--hostname", HOST, "--network=podman", "--publish", f"{gateway}:{PORT}:636",
            "--volume", "/data", "--log-driver=none",
            "--secret", f"{name},target=/data/ipa-server-install-options,mode=0400",
            IMAGE, "ipa-server-install", "-U", "--realm=DEMO.SVC", "--domain=demo.svc",
            "--no-ntp", "--no-host-dns"]


def wait_ready(name, gateway):
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        if run("podman", "inspect", "--format", "{{.State.Status}}", name) != "running":
            raise RuntimeError("FreeIPA exited during installation")
        # The installer writes volume-version before it has finished enabling services.
        check = subprocess.run(["podman", "exec", name, "systemctl", "is-system-running"],
                               text=True, capture_output=True, timeout=15)
        if check.stdout.strip() == "degraded":
            raise RuntimeError("FreeIPA systemd startup degraded")
        if check.returncode == 0 and check.stdout.strip() == "running":
            ca = run("podman", "exec", name, "cat", "/etc/ipa/ca.crt") + "\n"
            context = ssl.create_default_context(cadata=ca)
            try:
                with socket.create_connection((gateway, PORT), timeout=5) as conn:
                    with context.wrap_socket(conn, server_hostname=HOST):
                        return ca
            except (ConnectionRefusedError, TimeoutError):
                pass
        time.sleep(5)
    raise RuntimeError("timed out waiting for FreeIPA installation and LDAPS")


def objects(gateway, ca, users, reader):
    return [
        lab.obj("Service", "ipa", "demo", spec={"ports": [{"name": "ldaps", "port": 636, "targetPort": PORT}]}),
        {"apiVersion": "discovery.k8s.io/v1", "kind": "EndpointSlice",
         "metadata": {"name": "ipa", "namespace": "demo",
                      "labels": {"kubernetes.io/service-name": "ipa",
                                 "endpointslice.kubernetes.io/managed-by": "lab.obco.dev"}},
         "addressType": "IPv4", "ports": [{"name": "ldaps", "protocol": "TCP", "port": PORT}],
         "endpoints": [{"addresses": [gateway], "conditions": {"ready": True}}]},
        lab.obj("ConfigMap", "lab-freeipa-ca", data={"ca.crt": ca}),
        lab.secret("lab-freeipa-users", lab.NAMESPACE, users),
        lab.secret("lab-freeipa-reader", lab.NAMESPACE, {"password": reader}),
    ]


def provision(name, gateway):
    admin = secrets.token_hex(24)
    options = f"--admin-password={admin}\n--ds-password={secrets.token_hex(24)}\n"
    run("podman", "secret", "create", name, "-", data=options)
    run(*launch(name, gateway), timeout=300)
    ca = wait_ready(name, gateway)
    users = {scope + "-" + role: secrets.token_hex(24) for scope in lab.TENANTS for role in ROLES}
    reader = secrets.token_hex(24)
    records = "".join(f"{key} {value}\n" for key, value in users.items())
    script = Path(__file__).with_name("seed.sh").read_text()
    run("podman", "exec", "-i", name, "bash", "-ec", script,
        data=f"{admin}\nfederation {reader}\n" + records, timeout=300)
    lab.apply(objects(gateway, ca, users, reader))
    print("FreeIPA ready on ldaps://" + HOST + ":636 with 12 scoped users and groups")


def cleanup(state):
    if not state.exists():
        return
    name = state.read_text().strip()
    if not re.fullmatch(r"obco-ipa-[0-9a-f]{24}", name):
        raise RuntimeError("invalid FreeIPA fixture identifier")
    try:
        # Rootless Podman can finish unmounting the anonymous volume after the first removal returns.
        remove = ("podman", "rm", "--force", "--ignore", "--volumes", name)
        try:
            run(*remove)
        except RuntimeError:
            time.sleep(2)
            run(*remove)
    finally:
        run("podman", "secret", "rm", "--ignore", name)
    state.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["up", "down"])
    args = parser.parse_args()
    if not re.fullmatch("kind-[a-z0-9][a-z0-9-]*", lab.CONTEXT):
        raise RuntimeError("FreeIPA lab requires a disposable kind context")
    cluster = lab.CONTEXT.removeprefix("kind-")
    state = lab.ROOT / ".tmp/lab" / cluster / "freeipa-id"
    if args.action == "down":
        cleanup(state)
        return
    if os.getuid() == 0 or run("podman", "info", "--format", "{{.Host.Security.Rootless}}") != "true":
        raise RuntimeError("FreeIPA lab requires rootless Podman")
    gateway = bridge(cluster)
    lab.kube("get", "namespace", lab.NAMESPACE)
    run("podman", "pull", "--retry=3", IMAGE, timeout=300)
    lab.kube("create", "namespace", "demo")
    name = "obco-ipa-" + secrets.token_hex(12)
    state.parent.mkdir(parents=True, exist_ok=True)
    with state.open("x") as stream:
        stream.write(name)
    try:
        provision(name, gateway)
    except BaseException:
        cleanup(state)
        raise


if __name__ == "__main__":
    main()
