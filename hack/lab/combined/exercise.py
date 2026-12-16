"""Use scoped LDAP tokens for personal KV, PKI and Transit in each OpenBao namespace."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity
from plugins import verify
import tenant_pki
import tenant_transit


def personal_paths(bao, tenant, token, username):
    status, body = bao.request(tenant, "GET", "auth/token/lookup-self", token=token)
    identity.expect(status, 200, "LDAP entity lookup")
    entity = body["data"]["entity_id"]
    expected = identity.kube("-n", identity.NAMESPACE, "get", "identityentities.identity.obco.dev",
                             tenant + "-lab-person-" + username.removeprefix(tenant + "-"),
                             "-o", "jsonpath={.status.id}").strip()
    if not entity or entity != expected:
        raise RuntimeError("LDAP alias did not resolve to the managed entity")
    paths = ["lab-ldap-data/data/" + key + "/marker" for key in ("people/" + username, "entities/" + entity)]
    for path in paths:
        status, _ = bao.request(tenant, "POST", path, {"data": {"owner": username}}, token)
        identity.expect(status, 200, "write own folder")
        status, result = bao.request(tenant, "GET", path, token=token)
        identity.expect(status, 200, "read own folder")
        if result["data"]["data"]["owner"] != username:
            raise RuntimeError("wrong LDAP folder owner")
    return paths


def exercise(bao, users, *, mount="lab-ldap"):
    certs, encrypted = {}, {}
    for tenant in identity.TENANTS:
        admin = tenant + "-admin"
        with verify.login(bao, tenant, admin, users[admin], mount=mount) as (token, _):
            private = personal_paths(bao, tenant, token, admin)
            certs[tenant] = tenant_pki.issue(bao, tenant, token)
            encrypted[tenant] = tenant_transit.exercise(bao, tenant, token, certs[tenant])
        developer = tenant + "-developer"
        with verify.login(bao, tenant, developer, users[developer], mount=mount) as (token, _):
            personal_paths(bao, tenant, token, developer)
            for path in private:
                status, _ = bao.request(tenant, "GET", path, token=token)
                identity.expect(status, 403, "read another LDAP user's folder")
                status, _ = bao.request(tenant, "POST", path, {"data": {"owner": developer}}, token)
                identity.expect(status, 403, "update another LDAP user's folder")
            for path in ("team-pki/sign/entity", "team-pki/sign/workload", "team-transit/decrypt/workload"):
                status, _ = bao.request(tenant, "POST", path, {}, token)
                identity.expect(status, 403, "developer access to " + path)
    tenant_pki.verify_isolation(certs)
    for tenant in identity.TENANTS:
        admin = tenant + "-admin"
        with verify.login(bao, tenant, admin, users[admin], mount=mount) as (token, _):
            for source, value in encrypted.items():
                if tenant != source:
                    tenant_transit.verify_isolation(bao, tenant, token, value)
        print(f"{tenant}: LDAP entity and alias templates, PKI sign, Transit rewrap, mixed-version batch and tenant isolation passed")


if __name__ == "__main__":
    tenant_pki.setup()
    tenant_transit.setup()
    credentials = identity.read_secret("lab-ldap-users", identity.IDENTITY_NS)
    with identity.forward("openbao", "openbao-active", 8200) as port:
        exercise(identity.Bao(port), credentials)
