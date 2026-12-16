"""Exercise LDAP-backed Keycloak browser sessions through operator-managed OIDC."""
import copy
import json
import os
from pathlib import Path
import platform
import secrets
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import identity
from saas import operator_lab as oidc

EXAMPLES = identity.ROOT / "examples/kind/ldap/oidc"
MOUNT = "ldap-oidc"
KV = MOUNT + "-kv/data/"
ROLES = {"admin": {"platform", "release", "app"}, "subadmin": {"release", "app"},
         "namespace-admin": {"app"}, "developer": set()}
IDP = identity.IDENTITY_NS


def manifests(*paths):
    yq = os.environ.get("YQ") or str(identity.ROOT / "bin/yq")
    return json.loads(subprocess.check_output([yq, "eval-all", "-o=json", "[.]", *paths], text=True))


def keycloak():
    realm, deployment, service = manifests(HERE / "realm.yaml", HERE.parent / "keycloak.yaml")
    deployment["metadata"].setdefault("labels", {})["obco.dev/ldap-federation"] = "true"
    template = deployment["spec"]["template"]
    pod = template["spec"]
    volume, = [v for v in pod["volumes"] if v["name"] == "realm"]
    volume["secret"]["secretName"] = "ldap-oidc-realm"
    container = pod["containers"][0]
    # Mount only the public CA. The directory's private server key stays in its pod.
    pod["volumes"].append({"name": "ldap-ca", "secret": {"secretName": "lab-ldap-tls",
                            "items": [{"key": "tls.crt", "path": "ca.pem"}]}})
    container["volumeMounts"].append({"name": "ldap-ca", "mountPath": "/ldap-ca", "readOnly": True})
    container["env"].append({"name": "KC_TRUSTSTORE_PATHS", "value": "/ldap-ca/ca.pem"})
    for variable, secret, key in (("LDAP_BIND_CREDENTIAL", "lab-ldap-reader", "password"),
                                  ("OIDC_CLIENT_SECRET", "ldap-oidc-client", "client-secret")):
        container["env"].append({"name": variable, "valueFrom": {"secretKeyRef": {"name": secret, "key": key}}})
    content = json.dumps(realm)
    return [identity.secret("ldap-oidc-realm", IDP, {"obco-lab-realm.json": content}), deployment, service]


def stamp_versions(kube, deployment):
    template = deployment["spec"]["template"]
    pod = template["spec"]
    names = {v["secret"]["secretName"] for v in pod["volumes"] if "secret" in v}
    names.update(env["valueFrom"]["secretKeyRef"]["name"] for container in pod["containers"]
                 for env in container["env"] if "secretKeyRef" in env.get("valueFrom", {}))
    annotations = template["metadata"].setdefault("annotations", {})
    for name in sorted(names):
        version = kube.run("-n", IDP, "get", "secret", name, "-o", "jsonpath={.metadata.resourceVersion}").strip()
        if not version:
            raise RuntimeError("missing Secret resourceVersion for " + name)
        annotations["obco.dev/version-" + name] = version


def resources(templates, tenant):
    objects = copy.deepcopy(templates)
    for item in objects:
        meta, spec = item["metadata"], item["spec"]
        meta["namespace"] = identity.NAMESPACE
        meta.setdefault("labels", {})["obco.dev/profile"] = "ldap"
        spec["connectionRef"]["name"] = identity.CONNECTION
        if tenant == "root":
            continue
        spec["openbaoNamespace"] = "lab-" + tenant
        meta["name"] = meta["name"].replace("ldap-oidc-root", "ldap-oidc-" + tenant)
        if "accessorRefs" in spec:
            spec["accessorRefs"]["keycloak"]["authMountRef"]["name"] = "ldap-oidc-" + tenant
        if item["kind"] == "KVSecret":
            spec["dataFrom"][0]["secretRef"]["name"] = meta["name"]
        if item["kind"] == "JWTAuthRole":
            spec["boundClaims"]["groups"] = [tenant + "-" + spec["name"]]
        if item["kind"] == "IdentityGroupAlias":
            spec["aliasName"] = spec["aliasName"].replace("root-", tenant + "-", 1)
        for ref in ("groupRef", "memberGroupRef"):
            if ref in spec:
                spec[ref]["name"] = spec[ref]["name"].replace("ldap-oidc-root", "ldap-oidc-" + tenant)
    return objects


def deploy():
    kube = oidc.Kube(identity.CONTEXT)
    previous = kube.run("-n", IDP, "get", "deployment", "keycloak", "--ignore-not-found", "-o", "json")
    if previous and json.loads(previous)["metadata"].get("labels", {}).get("obco.dev/ldap-federation") != "true":
        raise RuntimeError("LDAP federation needs a fresh kind lab without an existing Keycloak deployment")
    existing = kube.run("-n", IDP, "get", "secret", "ldap-oidc-client", "--ignore-not-found", "-o", "name")
    client = (identity.read_secret("ldap-oidc-client", IDP) if existing else {"client-secret": secrets.token_urlsafe(32)})
    kube.apply([identity.secret("ldap-oidc-client", ns, client) for ns in (IDP, identity.NAMESPACE)])
    realm, deployment, service = keycloak()
    kube.apply([realm])
    stamp_versions(kube, deployment)
    kube.apply([deployment, service])
    kube.run("-n", IDP, "rollout", "status", "deployment/keycloak", "--timeout=300s")
    templates = manifests(*sorted(EXAMPLES.glob("*.yaml")))
    seeds = [identity.secret("ldap-oidc-" + tenant, identity.NAMESPACE, {"value": tenant}) for tenant in identity.TENANTS]
    kube.apply(seeds)
    objects = [item for tenant in identity.TENANTS for item in resources(templates, tenant)]
    kube.apply(objects)
    kube.wait(objects)
    print(f"LDAP federation: {len(objects)} operator objects Ready and Synced")


def check_access(bao, tenant, other, role, auth):
    token = auth["client_token"]
    try:
        metadata = auth.get("metadata") or {}
        if (metadata.get("ldap_uid") != f"{tenant}-{role}" or metadata.get("role") != role
                or metadata.get("oidc_issuer") != identity.ISSUER):
            raise RuntimeError("OIDC role or mapped directory claims do not match")
        policies = {"ldap-oidc-session", "ldap-oidc-" + role}
        if (not auth.get("entity_id") or set(auth.get("identity_policies") or []) != policies
                or auth.get("token_policies") or auth.get("external_namespace_policies")):
            raise RuntimeError("unexpected external group or inherited session policies")
        status, body = bao.request(tenant, "GET", KV + "shared/config", token=token)
        oidc.expect(status, 200, "read shared fixture")
        if body["data"]["data"]["value"] != tenant:
            raise RuntimeError("wrong namespace fixture")
        for area in ("platform", "release", "app"):
            path = KV + area + "/probe-" + role
            status, _ = bao.request(tenant, "POST", path, {"data": {"value": role}}, token)
            oidc.expect(status, 200 if area in ROLES[role] else 403, "write " + area)
        # Read the marker written through direct LDAP using the signed Keycloak UID.
        if role in ("admin", "developer"):
            own = metadata["ldap_uid"]
            peer = tenant + ("-admin" if role == "developer" else "-developer")
            for name in (own, peer):
                status, result = bao.request(tenant, "GET", f"lab-ldap-data/data/people/{name}/marker", token=token)
                oidc.expect(status, 200 if name == own else 403, "OIDC alias template")
                if name == own and result["data"]["data"]["owner"] != own:
                    raise RuntimeError("LDAP and OIDC folder identity mismatch")
        # The admin writes this marker first. Developers must be able to read it.
        status, body = bao.request(tenant, "GET", KV + "app/probe-admin", token=token)
        oidc.expect(status, 200, "read application marker")
        if body["data"]["data"]["value"] != "admin":
            raise RuntimeError("application marker mismatch")
        for scope, path in ((other, KV + "shared/config"), (tenant, "sys/mounts")):
            status, _ = bao.request(scope, "GET", path, token=token)
            oidc.expect(status, 403, "cross-namespace or privileged read")
    finally:
        status, _ = bao.request(tenant, "POST", "auth/token/revoke-self", {}, token)
        oidc.expect(status, 204, "revoke session")
    status, _ = bao.request(tenant, "GET", KV + "shared/config", token=token)
    oidc.expect(status, 403, "revoked session")


def login(bao, state, passwords, tenant, other, role, username, *, deny=False):
    user = {"username": username, "password": passwords[username]}
    requested = "" if role == "developer" and not deny else role
    status, body = oidc.browser_auth(bao, state, tenant, requested, user, mount=MOUNT)
    auth = body.get("auth") or {}
    if deny:
        if auth.get("client_token"):
            bao.request(tenant, "POST", "auth/token/revoke-self", {}, auth["client_token"])
            raise RuntimeError("wrong group received a token")
        if status not in (400, 403) or not any(marker in error.lower() for error in body.get("errors", [])
                                                for marker in oidc.OIDC_ERROR_MARKERS["binding"]):
            raise RuntimeError("expected an explicit OIDC group binding denial")
    else:
        oidc.expect(status, 200, "LDAP-backed OIDC login")
        check_access(bao, tenant, other, role, auth)


def main():
    deploy()
    passwords = identity.read_secret("lab-ldap-users", IDP)
    with identity.forward(IDP, "keycloak", 8080) as kc, identity.forward("openbao", "openbao-active", 8200) as port:
        local = platform.system() == "Linux" or os.environ.get("LAB_BROWSER_RUNNER") == "node"
        state = {"provider": "keycloak", "issuer": identity.ISSUER, "browser_route_port": kc,
                 "browser_route_host": "127.0.0.1" if local else "host.docker.internal"}
        bao = identity.Bao(port)
        for i, tenant in enumerate(identity.TENANTS):
            other = identity.TENANTS[(i + 1) % len(identity.TENANTS)]
            for role in ROLES:
                print(f"{tenant}/{role}: LDAP-backed Keycloak browser login")
                login(bao, state, passwords, tenant, other, role, tenant + "-" + role)
            login(bao, state, passwords, tenant, other, "admin", tenant + "-developer", deny=True)
            login(bao, state, passwords, tenant, other, "developer", other + "-developer", deny=True)
            print(f"{tenant}: scoped access, group and tenant denials, token revocation passed")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        raise SystemExit("LDAP federation failed; check Keycloak and directory readiness and fixture keys") from None
