#!/usr/bin/env python3
"""Seed a disposable OpenLDAP directory and reconcile the checked-in LDAP examples."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity

ROOT = identity.ROOT
IDENTITY = os.environ.get("LAB_IDENTITY_NAMESPACE", identity.IDENTITY_NS)
DIRECTORY = f"lab-ldap.{IDENTITY}.svc"
BASE = "dc=example,dc=org"
ROLES = ("admin", "subadmin", "namespace-admin", "developer")
TENANTS = ("root", "alpha", "beta")
DATA = ROLES + ("personal", "user", "forbidden")


def credentials(name, keys):
    if identity.kube("-n", IDENTITY, "get", "secret", name, "--ignore-not-found", "-o", "name"):
        return identity.read_secret(name, IDENTITY)
    values = {key: secrets.token_urlsafe(32) for key in keys}
    identity.apply([identity.secret(name, IDENTITY, values)])
    return values


def directory_ldif(users, reader):
    entries = [f"dn: {BASE}\nobjectClass: domain\ndc: example"]
    for ou in ("people", "groups", "services", "dynamic"):
        entries.append(f"dn: ou={ou},{BASE}\nobjectClass: organizationalUnit\nou: {ou}")
    accounts = {**users, "federation": reader}
    for scope in TENANTS:
        accounts[scope + "-backup"] = secrets.token_urlsafe(32)
    for name, password in accounts.items():
        ou = "people" if name in users else "services"
        dn = f"uid={name},ou={ou},{BASE}"
        encoded = base64.b64encode(password.encode()).decode()
        entries.append(f"dn: {dn}\nobjectClass: inetOrgPerson\nuid: {name}\ncn: {name}\n"
                       f"givenName: Lab\nsn: {name}\nmail: {name}@example.org\nuserPassword:: {encoded}")
        if name in users:
            entries.append(f"dn: cn={name},ou=groups,{BASE}\nobjectClass: groupOfNames\ncn: {name}\nmember: {dn}")
    return "\n\n".join(entries) + "\n"


def certificates(work):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=work, check=True, capture_output=True)

    openssl("req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "7", "-subj", "/CN=LDAP Lab CA",
            "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", "ca.key", "-out", "ca.crt")
    for name, usage in (("server", "serverAuth"), ("client", "clientAuth")):
        openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=lab-ldap",
                "-keyout", name + ".key", "-out", name + ".csr")
        (work / "extensions").write_text(f"extendedKeyUsage={usage}\n"
            f"subjectAltName=DNS:lab-ldap,DNS:{DIRECTORY},DNS:{DIRECTORY}.cluster.local,DNS:localhost\n")
        openssl("x509", "-req", "-days", "7", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
                "-in", name + ".csr", "-extfile", "extensions", "-out", name + ".crt")
    return {f: (work / f).read_text() for f in ("ca.crt", "server.crt", "server.key", "client.crt", "client.key")}


def prepare_directory(work):
    identity.apply([identity.obj("Namespace", IDENTITY, namespace="")])
    user_keys = [f"{scope}-{role}" for scope in TENANTS for role in ROLES]
    required = {
        (IDENTITY, "lab-ldap-credentials"): {"password"},
        (IDENTITY, "lab-ldap-reader"): {"password"},
        (IDENTITY, "lab-ldap-users"): set(user_keys),
        (IDENTITY, "lab-ldap-seed"): {"users.ldif", "root.conf"},
        (IDENTITY, "lab-ldap-tls"): {"tls.crt", "server.crt", "server.key"},
        (identity.NAMESPACE, "lab-ldap-bind"): {"password"},
        (identity.NAMESPACE, "lab-ldap-search"): {"password"},
        (identity.NAMESPACE, "lab-ldap-client"): {"tls.crt", "tls.key"},
    }
    # Replacing one credential would leave the running directory seeded with a different value.
    keys = "go-template={{.metadata.name}} {{range $k,$v := .data}}{{if $v}}{{$k}} {{end}}{{end}}"
    found = 0
    for (namespace, name), expected in required.items():
        fields = identity.kube("-n", namespace, "get", "secret", name, "--ignore-not-found", "-o", keys).split()
        if fields:
            if set(fields[1:]) != expected:
                raise RuntimeError(f"invalid LDAP fixture Secret {namespace}/{name}; recreate the disposable lab")
            found += 1
    if found != len(required):
        if found or identity.kube("-n", IDENTITY, "get", "deployment", "lab-ldap", "--ignore-not-found", "-o", "name"):
            raise RuntimeError("partial LDAP credentials; recreate the disposable lab")
        admin = credentials("lab-ldap-credentials", ["password"])
        reader = credentials("lab-ldap-reader", ["password"])
        users = credentials("lab-ldap-users", user_keys)
        identity.apply([identity.secret("lab-ldap-seed", IDENTITY, {
            "users.ldif": directory_ldif(users, reader["password"]),
            "root.conf": "rootpw " + admin["password"] + "\n"}),
            identity.secret("lab-ldap-bind", identity.NAMESPACE, admin),
            identity.secret("lab-ldap-search", identity.NAMESPACE, reader)])
        pair = certificates(work)
        identity.apply([identity.secret("lab-ldap-tls", IDENTITY, {
            "tls.crt": pair["ca.crt"], "server.crt": pair["server.crt"], "server.key": pair["server.key"]}),
            identity.secret("lab-ldap-client", identity.NAMESPACE, {
                "tls.crt": pair["client.crt"], "tls.key": pair["client.key"]})])
    return (identity.read_secret("lab-ldap-tls", IDENTITY)["tls.crt"],
            identity.read_secret("lab-ldap-client", identity.NAMESPACE)["tls.crt"])


def resources(scope, ca, client, *, simple_only=False):
    folder = ROOT / "examples/kind/ldap"
    files = sorted((folder / "simple").glob("*.yaml"))
    if not simple_only:
        files.extend(sorted((folder / "advanced").glob("*.yaml")))
    docs = json.loads(subprocess.check_output([os.environ.get("YQ") or ROOT / "bin/yq", "ea", "-o=json", "[.]", *files]))
    for obj in docs:
        obj["metadata"]["namespace"] = identity.NAMESPACE
        obj["metadata"].setdefault("labels", {})["obco.dev/profile"] = "ldap"
        obj["metadata"]["name"] = scope + "-" + obj["metadata"]["name"]
        spec = obj["spec"]
        spec["connectionRef"]["name"] = identity.CONNECTION
        spec["driftInterval"] = "30s"
        if scope != "root":
            spec["openbaoNamespace"] = "lab-" + scope
        for key in ("name", "aliasName", "entityName", "dn", "username", "usernameTemplate"):
            if key in spec:
                spec[key] = spec[key].replace("root-", scope + "-")
        for key in ("entityRef", "groupRef", "mountRef"):
            if key in spec:
                spec[key]["name"] = scope + "-" + spec[key]["name"]
        for entry in spec.get("accessorRefs", {}).values():
            ref = entry["authMountRef"]
            ref["name"] = scope + "-" + ref["name"]
        for ref in spec.get("policyRefs", []):
            ref["name"] = scope + "-" + ref["name"]
        if obj["kind"] in ("LDAPAuthConfig", "LDAPSecretsConfig"):
            spec.update(url="ldaps://" + DIRECTORY + ":6360", certificate=ca, clientTLSCert=client,
                        clientTLSKeySecretRef={"name": "lab-ldap-client", "key": "tls.key"})
    for key in DATA:
        name = f"ldap-{scope}-{key}"
        docs.append(identity.cr("KVSecret", name, {"mountPath": "lab-ldap-data", "path": key,
                    "dataFrom": [{"secretRef": {"name": name}}]}, scope))
    return docs


def main():
    if not identity.CONTEXT.startswith("kind-"):
        raise SystemExit("A disposable kind context is required")
    with tempfile.TemporaryDirectory(prefix="obco-lab-ldap-") as directory:
        ca, client = prepare_directory(Path(directory))
    values = {"configNamespace": identity.NAMESPACE, "connection": identity.CONNECTION}
    for kind in ("auth", "secrets"):
        values[kind] = {"sha256": (ROOT / f".tmp/lab/plugins/{kind}.sha256").read_text().strip()}
    subprocess.run([str(ROOT / "bin/helm"), "upgrade", "--install", "lab-ldap", str(ROOT / "hack/lab/plugins/chart"),
                    "--kube-context", identity.CONTEXT, "--namespace", IDENTITY, "--values", "-",
                    "--wait", "--timeout", "5m"], check=True, input=json.dumps(values).encode(), stdout=subprocess.DEVNULL)
    for kind in ("auth", "secrets"):
        identity.kube("-n", identity.NAMESPACE, "wait", "--for=condition=Ready", "--timeout=5m",
                      "plugins.sys.obco.dev/lab-" + kind + "-ldap")
    apply_tenants([])
    objects = [item for scope in TENANTS for item in resources(scope, ca, client)]
    apply_resources(objects)
    print("LDAP auth, policy and credential resources Ready in root, lab-alpha and lab-beta")


def apply_tenants(plugins):
    namespaces = plugins + [identity.cr("BaoNamespace", "lab-" + name, {"name": "lab-" + name}) for name in TENANTS[1:]]
    identity.apply(namespaces)
    identity.wait_ready(namespaces)
    identity.apply([identity.secret(f"ldap-{scope}-{key}", identity.NAMESPACE, {"value": f"{scope}/{key}"})
                    for scope in TENANTS for key in DATA])


def apply_resources(objects):
    phases = ({"AuthMount", "SecretsMount", "PasswordPolicy", "ACLPolicy"},
                  {"LDAPAuthConfig", "LDAPSecretsConfig", "KVSecret"},
                  {"IdentityGroup", "IdentityEntity"},
                  {"IdentityGroupMembership", "IdentityEntityAlias"},
                  {"LDAPAuthUser", "LDAPAuthGroup", "LDAPSecretsDynamicRole", "LDAPSecretsStaticRole"})
    unknown = {item["kind"] for item in objects} - set().union(*phases)
    if unknown:
        raise ValueError(f"unhandled LDAP resources: {sorted(unknown)}")
    for kinds in phases:
        group = [item for item in objects if item["kind"] in kinds]
        identity.apply(group)
        identity.wait_ready(group)


if __name__ == "__main__":
    main()
