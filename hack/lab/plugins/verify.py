#!/usr/bin/env python3
"""Exercise real LDAPS logins, namespace isolation and leased directory accounts."""
from contextlib import contextmanager
import re
import subprocess
import time

if __package__:
    from .install import BASE, DATA, DIRECTORY, IDENTITY, ROLES, TENANTS, identity, resources
else:
    from install import BASE, DATA, DIRECTORY, IDENTITY, ROLES, TENANTS, identity, resources

DYNAMIC = "lab-ldap-secrets/creds/temporary"
STATIC = "lab-ldap-secrets/static-cred/backup"
ROTATE = "lab-ldap-secrets/rotate-role/backup"


def bind(username, ou, password, valid=True):
    if not identity.CONTEXT.startswith("kind-"):
        raise RuntimeError("LDAP bind checks require a disposable kind context")
    if not password or not re.fullmatch(r"[a-zA-Z0-9_-]+", username):
        raise RuntimeError("LDAP credentials missing or malformed")
    dn = f"uid={username},ou={ou},{BASE}"
    # OpenLDAP may verify localhost against the pod hostname. Use the certificate's service DNS name.
    # OpenLDAP's -y requires a file. Keep its contents off kubectl's command line.
    check = '''set -eu
    file=$(mktemp /data/.bind.XXXXXXXX)
    trap 'rm -f "$file"' EXIT
    cat > "$file"
    LDAPTLS_REQCERT=demand LDAPTLS_CACERT=/tls/tls.crt /opt/bitnami/openldap/bin/ldapwhoami -x -H "$2" -D "$1" -y "$file"
    '''
    result = subprocess.run(["kubectl", "--context", identity.CONTEXT, "-n", IDENTITY, "exec", "-i",
                             "deployment/lab-ldap", "--", "bash", "-c", check, "ldap-bind",
                             dn, f"ldaps://{DIRECTORY}:6360"],
                            input=password, text=True, capture_output=True, timeout=30)
    if result.returncode == 0:
        if not valid or result.stdout.strip().lower() != "dn:" + dn.lower():
            raise RuntimeError("unexpected LDAPS bind success or identity")
    elif "Can't contact LDAP server" in result.stderr:
        raise RuntimeError(f"LDAPS connection or TLS handshake failed for {DIRECTORY}")
    elif valid or result.returncode != 49 or "Invalid credentials (49)" not in result.stderr:
        raise RuntimeError(f"unexpected LDAPS bind failure for {ou} (exit {result.returncode})")


@contextmanager
def login(bao, scope, name, password, *, mount="lab-ldap"):
    status, result = bao.request(scope, "POST", f"auth/{mount}/login/{name}", {"password": password})
    identity.expect(status, 200, scope + " LDAP login")
    auth = result["auth"]
    token = auth["client_token"]
    try:
        if not token or not {"ldap-session", "ldap-inspect"}.issubset(auth["policies"]):
            raise RuntimeError("LDAP token did not receive configured session policies")
        member = name in (scope + "-admin", scope + "-developer")
        folders = mount.removeprefix("lab-") + "-folders"
        if (folders in (auth.get("identity_policies") or [])) != member:
            raise RuntimeError("incorrect LDAP identity group membership")
        if folders in auth.get("token_policies", []):
            raise RuntimeError("personal folders granted by the login mount")
        yield token, set(auth["policies"])
    finally:
        status, _ = bao.request(scope, "POST", "auth/token/revoke-self", {}, token)
        identity.expect(status, 204, "revoke LDAP token")


def deny_foreign_folders(bao, scope, token, name):
    status, result = bao.request(scope, "GET", "auth/token/lookup-self", token=token)
    identity.expect(status, 200, "foreign LDAP identity lookup")
    entity = result["data"]["entity_id"]
    if not entity:
        raise RuntimeError("missing foreign LDAP entity")
    for folder in ("people/" + name, "entities/" + entity):
        path = "lab-ldap-data/data/" + folder + "/marker"
        status, _ = bao.request(scope, "GET", path, token=token)
        identity.expect(status, 403, "foreign LDAP read")
        status, _ = bao.request(scope, "POST", path, {"data": {"owner": name}, "options": {"cas": 0}}, token)
        identity.expect(status, 403, "foreign LDAP write")


def check_role(bao, scope, role, password):
    leased = None
    with login(bao, scope, scope + "-" + role, password) as (token, policies):
        expected = {role}
        if role == "developer":
            expected.update({"user", "personal"})
        mapped = {"ldap-" + key for key in expected}
        if role in ("admin", "developer"):
            mapped.add("ldap-folders")
        if policies - {"default", "ldap-session", "ldap-inspect"} != mapped:
            raise RuntimeError(f"{scope} {role} unexpected group or direct policy grants")

        def request(path, status, method="GET"):
            actual, result = bao.request(scope, method, path, {} if method == "POST" else None, token)
            identity.expect(actual, status, f"{scope} {role} {path}")
            return result

        for key in DATA:
            result = request("lab-ldap-data/data/" + key, 200 if key in expected else 403)
            if key in expected and result["data"]["data"]["value"] != f"{scope}/{key}":
                raise RuntimeError("read another tenant's LDAP fixture")
        request("sys/mounts", 403)
        if role in ("admin", "subadmin"):
            result = request(DYNAMIC, 200)
            leased = result["data"]
            if not result.get("lease_id") or not 0 < result["lease_duration"] <= 300:
                raise RuntimeError("dynamic LDAP account has no bounded lease")
            if not leased["username"].startswith(scope + "-temporary-") or len(leased["password"]) != 32:
                raise RuntimeError("LDAP username template or password policy ignored")
            if leased.get("distinguished_names") != [f"uid={leased['username']},ou=dynamic,{BASE}"]:
                raise RuntimeError("LDAP lease points outside the dynamic account subtree")
            bind(leased["username"], "dynamic", leased["password"])
        else:
            request(DYNAMIC, 403)
        if role in ("admin", "namespace-admin"):
            current = request(STATIC, 200)["data"]
            if current["username"] != scope + "-backup" or current["rotation_period"] != 86400:
                raise RuntimeError("LDAP static role returned unexpected account or rotation interval")
            bind(current["username"], "services", current["password"])
        else:
            request(STATIC, 403)
        if role == "admin":
            request(ROTATE, 204, "POST")
            rotated = request(STATIC, 200)["data"]
            if rotated["password"] == current["password"]:
                raise RuntimeError("static password unchanged after rotation")
            bind(current["username"], "services", rotated["password"])
            bind(current["username"], "services", current["password"], valid=False)
        else:
            request(ROTATE, 403, "POST")
    if leased:
        deadline = time.monotonic() + 30
        while True:
            try:
                bind(leased["username"], "dynamic", leased["password"], valid=False)
                break
            except RuntimeError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)


def group_lifecycle(bao, password):
    group = next(o for o in resources("alpha", "", "") if o["kind"] == "LDAPAuthGroup"
                 and o["spec"]["name"] == "alpha-developer")
    try:
        identity.kube("-n", identity.NAMESPACE, "delete", "ldapauthgroup.auth.obco.dev",
                      group["metadata"]["name"], "--wait", "--timeout=120s")
        with login(bao, "alpha", "alpha-developer", password) as (token, policies):
            if "ldap-developer" in policies or "ldap-user" not in policies:
                raise RuntimeError("deleting LDAPAuthGroup did not isolate the group grant")
            status, _ = bao.request("alpha", "GET", "lab-ldap-data/data/developer", token=token)
            identity.expect(status, 403, "deleted group policy")
    finally:
        identity.apply([group])
        identity.wait_ready([group])
    check_role(bao, "alpha", "developer", password)


def main():
    users = identity.read_secret("lab-ldap-users", IDENTITY)
    with identity.forward("openbao", "openbao-active", 8200) as port:
        bao = identity.Bao(port)
        for scope in TENANTS:
            name = scope + "-developer"
            status, _ = bao.request(scope, "POST", "auth/lab-ldap/login/" + name,
                                    {"password": users[name] + "-incorrect"})
            if status not in (400, 403):
                raise RuntimeError("incorrect LDAP password was not rejected")
            for role in ROLES:
                check_role(bao, scope, role, users[scope + "-" + role])
            for peer in TENANTS:
                if peer == scope:
                    continue
                foreign = peer + "-admin"
                with login(bao, scope, foreign, users[foreign]) as (token, _):
                    deny_foreign_folders(bao, scope, token, foreign)
                    for path in ("lab-ldap-data/data/admin", STATIC, DYNAMIC):
                        status, _ = bao.request(scope, "GET", path, token=token)
                        identity.expect(status, 403, "foreign directory group in " + scope)
            print(f"PASS: {scope} LDAP policy matrix, cross-tenant denials, lease revocation and static rotation")
        group_lifecycle(bao, users["alpha-developer"])
        print("PASS: group removal revoked the grant on fresh login, direct grant survived, group restored")


if __name__ == "__main__":
    main()
