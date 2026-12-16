"""Check 300 external group aliases per login with real Keycloak browser sessions."""
from contextlib import ExitStack
import copy
import json
import os
from pathlib import Path
import platform
import random
import secrets
import subprocess
import sys
import time

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import identity as lab
from kind_coverage import current
from saas import operator_lab as oidc

EXAMPLES = lab.ROOT / "examples/kind/groups"
COUNT = 300
MARKERS = {1: "first", 150: "middle", COUNT: "last"}
SUBJECT = {t: f"00000000-0000-4000-8000-{i:012d}" for i, t in enumerate(lab.TENANTS, 1)}
MOUNT = "team-groups"
IDP = lab.IDENTITY_NS


def manifests(*paths):
    yq = os.environ.get("YQ") or lab.ROOT / "bin/yq"
    return json.loads(subprocess.check_output([yq, "ea", "-o=json", "[.]", *paths]))


def group_names(tenant):
    return [f"{tenant}-g{i:03d}" for i in range(1, COUNT + 1)]


def username(tenant):
    callsign = random.Random("aviation-" + tenant).choice(("falcon", "airbus", "skyhawk", "jetstream"))
    return tenant + "-" + callsign


def realm(values, remove_last):
    client = {"clientId": "openbao", "enabled": True, "protocol": "openid-connect",
              "secret": values["client-secret"], "publicClient": False,
              "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
              "redirectUris": [oidc.CALLBACK], "protocolMappers": [{
                  "name": "groups", "protocol": "openid-connect", "protocolMapper": "oidc-group-membership-mapper",
                  "config": {"claim.name": "groups", "full.path": "false", "id.token.claim": "true",
                             "access.token.claim": "false", "userinfo.token.claim": "true"}}]}
    groups, users = [], []
    for tenant in lab.TENANTS:
        names = group_names(tenant)
        groups.extend({"name": name} for name in names)
        users.append({"id": SUBJECT[tenant], "username": username(tenant), "enabled": True,
                      "email": tenant + "@example.invalid", "emailVerified": True,
                      "firstName": tenant, "lastName": "Member",
                      "credentials": [{"type": "password", "value": values[tenant], "temporary": False}],
                      "groups": ["/" + name for name in (names[:-1] if remove_last else names)]})
    return {"realm": "obco-lab", "enabled": True, "sslRequired": "none",
            "clients": [client], "groups": groups, "users": users}


def keycloak(kube, values, remove_last=False):
    deployment, service = manifests(LAB / "keycloak.yaml")
    content = json.dumps(realm(values, remove_last))
    pod = deployment["spec"]["template"]
    source = "groups-realm-reduced" if remove_last else "groups-realm-full"
    volume, = [v for v in pod["spec"]["volumes"] if v["name"] == "realm"]
    volume["secret"]["secretName"] = source
    # Each import starts with an empty database. Preserve the users' sub IDs across imports.
    deployment["spec"]["strategy"] = {"type": "Recreate"}
    kube.apply([lab.secret(source, IDP, {"obco-lab-realm.json": content})])
    kube.apply([deployment, service])
    kube.run("-n", IDP, "rollout", "status", "deployment/keycloak", "--timeout=360s")


def resources(tenant, templates):
    mount, config, role, entity, entity_alias, group, alias, parent, membership, kv, shared, first, marker = copy.deepcopy(templates)
    member = copy.deepcopy(role)
    member["metadata"]["name"] = "root-member"
    member["spec"].update(name="member", boundClaims={"groups": ["root-g001"]})
    entity_alias["spec"]["aliasName"] = SUBJECT[tenant]
    objects = [mount, config, role, member, entity, entity_alias, parent, membership, kv, shared, first, marker]
    for label in ("middle", "changed"):
        policy = copy.deepcopy(marker)
        policy["metadata"]["name"] = "root-" + label
        policy["spec"].update(name="probe-" + label, policy=marker["spec"]["policy"].replace("/last", "/" + label))
        objects.append(policy)
    for obj in objects:
        obj["metadata"]["name"] = obj["metadata"]["name"].replace("root-", tenant + "-", 1)
    for binding in (role, member):
        claim = binding["spec"]["boundClaims"]["groups"]
        claim[0] = claim[0].replace("root-", tenant + "-")
    entity_alias["spec"]["entityRef"]["name"] = entity["spec"]["name"] = entity["metadata"]["name"]
    membership["spec"]["groupRef"]["name"] = parent["spec"]["name"] = parent["metadata"]["name"]
    membership["spec"]["memberGroupSelector"]["matchLabels"]["obco.dev/group-scope"] = tenant
    for i, name in enumerate(group_names(tenant), 1):
        external, mapping = copy.deepcopy(group), copy.deepcopy(alias)
        external["metadata"]["name"] = external["spec"]["name"] = name
        external["metadata"]["labels"]["obco.dev/group-scope"] = tenant
        external["spec"]["policies"] = ["probe-" + MARKERS[i]] if i in MARKERS else []
        mapping["metadata"]["name"] = mapping["spec"]["aliasName"] = mapping["spec"]["groupRef"]["name"] = name
        objects.extend((external, mapping))
    for obj in objects:
        obj["metadata"]["namespace"] = lab.NAMESPACE
        obj["metadata"].setdefault("labels", {})["obco.dev/profile"] = "groups"
        obj["spec"]["connectionRef"]["name"] = lab.CONNECTION
        if tenant != "root":
            obj["spec"]["openbaoNamespace"] = "lab-" + tenant
    return objects


def reconcile(kube, objects):
    for start in range(0, len(objects), 100):
        kube.apply(objects[start:start + 100])
    return wait_current(kube, objects, 720)


def wait_current(kube, objects, timeout):
    pending = {}
    for obj in objects:
        resource = obj["kind"] + "." + obj["apiVersion"].split("/")[0]
        pending.setdefault(resource, set()).add(obj["metadata"]["name"])
    deadline = time.monotonic() + timeout
    observed = {}
    while pending:
        for resource, names in list(pending.items()):
            result = kube.run("-n", lab.NAMESPACE, "get", resource, "-l", "obco.dev/profile=groups", "-o", "json")
            ready = {o["metadata"]["name"]: o for o in json.loads(result)["items"] if current(o)}
            missing = names - ready.keys()
            if missing:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"groups readiness timeout: {resource} {sorted(missing)[:5]}")
                continue
            for name in names:
                obj = ready[name]
                observed[obj["kind"], name] = obj["status"]
            del pending[resource]
        if pending:
            time.sleep(4)
    return observed


def setup(kube, values):
    kube.apply([lab.obj("Namespace", IDP, namespace="")])
    if kube.run("-n", IDP, "get", "deployment", "keycloak", "--ignore-not-found", "-o", "name"):
        raise RuntimeError("group profile requires a fresh lab without Keycloak")
    kube.apply([lab.secret("groups-client", lab.NAMESPACE, {"client-secret": values["client-secret"]})])
    namespaces = [lab.cr("BaoNamespace", "lab-" + t, {"name": "lab-" + t}) for t in lab.TENANTS[1:]]
    kube.apply(namespaces)
    lab.wait_ready(namespaces)
    keycloak(kube, values)
    templates = manifests(*(EXAMPLES / f for f in ("oidc.yaml", "membership.yaml", "access.yaml")))
    objects = [obj for t in lab.TENANTS for obj in resources(t, templates)]
    aliases = {"IdentityGroupAlias", "IdentityEntityAlias"}
    later = aliases | {"IdentityGroupMembership"}
    status = reconcile(kube, [o for o in objects if o["kind"] not in later])
    status.update(reconcile(kube, [o for o in objects if o["kind"] in aliases]))
    status.update(reconcile(kube, [o for o in objects if o["kind"] == "IdentityGroupMembership"]))
    print(f"{len(objects)} operator objects Ready and Synced")
    return objects, status


def verify_membership(status, tenant, auth, entity, removed, *, attached=True):
    expected = [status["IdentityGroup", n]["id"] for n in group_names(tenant)]
    parent = tenant + "-parent"
    if not all(expected) or len(set(expected)) != COUNT:
        raise RuntimeError("expected 300 distinct external groups")
    if attached and sorted(status["IdentityGroupMembership", parent]["memberGroupIDs"]) != sorted(expected):
        raise RuntimeError("internal membership did not resolve exactly 300 distinct groups")
    if not auth.get("entity_id") or auth["entity_id"] != status["IdentityEntity", tenant + "-groups"]["id"]:
        raise RuntimeError("browser subject did not resolve to the operator-managed entity")
    if sorted(entity["direct_group_ids"]) != sorted(expected[:-1] if removed else expected):
        raise RuntimeError("external group set was truncated, stale or incorrect")
    inherited = [status["IdentityGroup", parent]["id"]] if attached else []
    if entity["inherited_group_ids"] != inherited:
        raise RuntimeError("unexpected inherited membership")


def check_access(bao, tenant, auth, last, *, attached=True):
    allowed = {"first", "middle"}
    if attached:
        allowed.add("shared")
    if last:
        allowed.add(last)
    if (auth.get("token_policies") or auth.get("external_namespace_policies")
            or set(auth.get("identity_policies") or []) != {"probe-" + p for p in allowed}):
        raise RuntimeError("unexpected group policy set")
    check_markers(bao, tenant, auth["client_token"], allowed)


def check_markers(bao, tenant, token, allowed):
    for marker in ("first", "middle", "last", "changed", "shared", "forbidden"):
        code, _ = bao.request(tenant, "POST", "group-markers/data/" + marker, {"data": {"probe": tenant}}, token)
        lab.expect(code, 200 if marker in allowed else 403, "group marker " + marker)


def revoke(bao, tenant, token):
    code, _ = bao.request(tenant, "POST", "auth/token/revoke-self", {}, token)
    lab.expect(code, 204, "revoke group session")
    code, _ = bao.request(tenant, "POST", "group-markers/data/first", {"data": {"probe": tenant}}, token)
    lab.expect(code, 403, "revoked group session")


def login(bao, state, values, tenant, user, role, deny=False):
    credentials = {"username": username(user), "password": values[user]}
    code, response = oidc.browser_auth(bao, state, tenant, role, credentials, mount=MOUNT)
    auth = response.get("auth") or {}
    if not deny:
        lab.expect(code, 200, "group login")
        return auth
    if auth.get("client_token"):
        bao.request(tenant, "POST", "auth/token/revoke-self", {}, auth["client_token"])
        raise RuntimeError("group mismatch issued a token")
    if code not in (400, 403) or not any(marker in error.lower() for error in response.get("errors", [])
                                        for marker in oidc.OIDC_ERROR_MARKERS["binding"]):
        raise RuntimeError("login failed without an explicit group binding denial")


def phase(bao, values, status, last, *, attached=True, retain_until=None):
    sessions = {}
    reader = lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"]
    with ExitStack() as cleanup, lab.forward(IDP, "keycloak", 8080) as port:
        local = platform.system() == "Linux" or os.environ.get("LAB_BROWSER_RUNNER") == "node"
        state = {"provider": "keycloak", "issuer": lab.ISSUER, "browser_route_port": port,
                 "browser_route_host": "127.0.0.1" if local else "host.docker.internal"}
        for tenant in lab.TENANTS:
            if last == "last":
                for foreign in lab.TENANTS:
                    if foreign != tenant:
                        login(bao, state, values, tenant, foreign, "full", deny=True)
            if not last:
                login(bao, state, values, tenant, tenant, "full", deny=True)
            auth = login(bao, state, values, tenant, tenant, "full" if last else "member")
            sessions[tenant] = auth["client_token"]
            (retain_until or cleanup).callback(revoke, bao, tenant, sessions[tenant])
            code, result = bao.request(tenant, "GET", "identity/entity/id/" + auth["entity_id"], token=reader)
            lab.expect(code, 200, "group readback")
            verify_membership(status, tenant, auth, result["data"], not last, attached=attached)
            parent = status["IdentityGroup", tenant + "-parent"]["id"]
            code, result = bao.request(tenant, "GET", "identity/group/id/" + parent, token=reader)
            lab.expect(code, 200, "internal group readback")
            expected = status["IdentityGroupMembership", tenant + "-parent"]["memberGroupIDs"] if attached else []
            if sorted(result["data"]["member_group_ids"] or []) != sorted(expected):
                raise RuntimeError("internal group has unexpected members")
            check_access(bao, tenant, auth, last, attached=attached)
            print(f"{tenant}: verified {COUNT if last else COUNT - 1} direct groups, "
                  f"{len(expected)} nested groups and {last or 'removed'} permission")
    return sessions


def membership_lifecycle(kube, bao, values, status, objects, sessions):
    memberships = [obj for obj in objects if obj["kind"] == "IdentityGroupMembership"]
    names = [obj["metadata"]["name"] for obj in memberships]
    kube.run("-n", lab.NAMESPACE, "delete", "identitygroupmemberships.identity.obco.dev",
             *names, "--wait=true", "--timeout=180s")
    try:
        # Check the original tokens before another login can refresh external membership.
        for tenant, token in sessions.items():
            check_markers(bao, tenant, token, {"first", "middle", "changed"})
        phase(bao, values, status, "changed", attached=False)
    finally:
        status.update(reconcile(kube, memberships))
    for tenant, token in sessions.items():
        check_markers(bao, tenant, token, {"first", "middle", "changed", "shared"})
    phase(bao, values, status, "changed")


def main():
    kube = oidc.Kube(lab.CONTEXT)
    values = {key: secrets.token_urlsafe(32) for key in (*lab.TENANTS, "client-secret")}
    objects, status = setup(kube, values)
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        with ExitStack() as cleanup:
            sessions = phase(bao, values, status, "last", retain_until=cleanup)
            changed = [o for o in objects if o["kind"] == "IdentityGroup" and o["spec"]["name"].endswith("-g300")]
            for obj in changed:
                obj["spec"]["policies"] = ["probe-changed"]
            reconcile(kube, changed)
            for tenant, token in sessions.items():
                check_markers(bao, tenant, token, {"first", "middle", "changed", "shared"})
            phase(bao, values, status, "changed")
            membership_lifecycle(kube, bao, values, status, objects, sessions)
        keycloak(kube, values, remove_last=True)
        phase(bao, values, status, None)
    # Group changes can requeue aliases. Require all 900 in one fresh list before reporting coverage.
    wait_current(kube, [o for o in objects if o["kind"] == "IdentityGroupAlias"], 90)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        raise SystemExit("groups lab failed; response details withheld") from None
