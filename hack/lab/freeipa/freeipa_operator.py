"""Exercise the same tenant policies and certificate flow with FreeIPA groups."""
import json
from pathlib import Path
import subprocess
import sys

LAB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LAB), str(LAB / "combined")]
import identity
import exercise
from plugins import install, verify


def resources(tenant, ca):
    config = json.loads(subprocess.check_output([
        identity.ROOT / "bin/yq", "-o=json", ".spec", identity.ROOT / "examples/kind/freeipa/auth.yaml"]))
    objects = install.resources(tenant, "", "", simple_only=True)
    for obj in objects:
        spec = obj["spec"]
        if obj["kind"] == "LDAPAuthConfig":
            config.update(certificate=ca, connectionRef=spec["connectionRef"], policyRefs=spec["policyRefs"])
            if tenant != "root":
                config["openbaoNamespace"] = "lab-" + tenant
            obj["spec"] = config
        elif obj["kind"] == "LDAPAuthGroup" and spec["name"] != "personal":
            spec["name"] = "team-" + spec["name"]
        elif obj["kind"] == "ACLPolicy":
            spec["policy"] = "\n".join(line for line in spec["policy"].splitlines()
                                         if "lab-ldap-secrets/" not in line)
    return objects


def deploy():
    ca = identity.kube("-n", identity.NAMESPACE, "get", "configmap", "lab-freeipa-ca",
                       "-o", "jsonpath={.data.ca\\.crt}")
    if not ca.startswith("-----BEGIN CERTIFICATE-----"):
        raise RuntimeError("FreeIPA CA is missing")
    chart = LAB / "plugins/chart"
    digest = (identity.ROOT / ".tmp/lab/plugins/auth.sha256").read_text().strip()
    version = subprocess.check_output([identity.ROOT / "bin/yq", ".auth.version", chart / "values.yaml"],
                                      text=True).strip()
    plugin = identity.obj("Plugin", "lab-auth-ldap", api="sys.obco.dev/v1alpha1", spec={
        "connectionRef": {"name": identity.CONNECTION}, "deletionPolicy": "Orphan", "type": "auth",
        "name": "lab-auth-ldap", "command": "openbao-plugin-auth-ldap", "version": version, "sha256": digest})
    install.apply_tenants([plugin])
    objects = [item for tenant in identity.TENANTS for item in resources(tenant, ca)]
    install.apply_resources(objects)


def check_users(bao, users):
    for tenant in identity.TENANTS:
        for role in install.ROLES:
            user = tenant + "-" + role
            with verify.login(bao, tenant, user, users[user]) as (token, policies):
                if policies.intersection({"ldap-" + r for r in install.ROLES}) != {"ldap-" + role}:
                    raise RuntimeError("FreeIPA group mapping mismatch")
                for target in install.ROLES:
                    status, _ = bao.request(tenant, "GET", "lab-ldap-data/data/" + target, token=token)
                    identity.expect(status, 200 if target == role else 403, "FreeIPA role boundaries")
        for peer in identity.TENANTS:
            if peer == tenant:
                continue
            other = peer + "-admin"
            with verify.login(bao, tenant, other, users[other]) as (token, _):
                status, _ = bao.request(tenant, "GET", "lab-ldap-data/data/admin", token=token)
                identity.expect(status, 403, "foreign FreeIPA group")
                verify.deny_foreign_folders(bao, tenant, token, other)
        print(f"{tenant}: FreeIPA group mappings and tenant boundaries passed")


if __name__ == "__main__":
    deploy()
    exercise.tenant_pki.setup()
    exercise.tenant_transit.setup()
    credentials = identity.read_secret("lab-freeipa-users", identity.NAMESPACE)
    with identity.forward("openbao", "openbao-active", 8200) as port:
        client = identity.Bao(port)
        check_users(client, credentials)
        exercise.exercise(client, credentials)
