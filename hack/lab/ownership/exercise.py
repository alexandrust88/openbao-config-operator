"""Check duplicate claims, namespace isolation and adoption across two connections."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
import re
import secrets
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity as lab

SOURCE = lab.ROOT / "examples/kind/ownership"
SCOPES = ("root", "ownership-alpha", "ownership-beta")
PATH = "sys/policies/password/"


def fixtures():
    connection, owner, contender = json.loads(subprocess.check_output([
        os.environ.get("YQ") or lab.ROOT / "bin/yq", "ea", "-o=json", "[.]",
        SOURCE / "connection.yaml", SOURCE / "password-policy.yaml"]))
    if lab.CONNECTION == connection["metadata"]["name"]:
        raise ValueError("LAB_CONNECTION must differ from the secondary ownership connection")
    connection["metadata"]["namespace"] = lab.NAMESPACE
    connection["spec"]["serverRef"]["name"] = lab.CONNECTION
    owner["spec"]["connectionRef"]["name"] = lab.CONNECTION
    target = "falcon-gamma-" + secrets.token_hex(5)
    pairs = {}
    for index, scope in enumerate(SCOPES):
        pair = copy.deepcopy((owner, contender))
        for obj in pair:
            obj["metadata"]["namespace"] = lab.NAMESPACE
            obj["spec"]["name"] = target
            if scope != "root":
                obj["metadata"]["name"] += "-" + scope
                obj["spec"]["openbaoNamespace"] = "lab-" + scope
                obj["spec"]["policy"] = re.sub(r"^length = (\d+)", lambda m: f"length = {int(m[1]) + index}",
                                               obj["spec"]["policy"])
        pairs[scope] = pair
    return connection, pairs


def create(obj):
    lab.kube("create", "-f", "-", data=json.dumps(obj))


def delete(obj):
    lab.kube("-n", lab.NAMESPACE, "delete", obj["kind"].lower(), obj["metadata"]["name"], "--wait", "--timeout=120s")


def settled(current, expected):
    generation = current["metadata"]["generation"]
    status = current.get("status", {})
    conditions = {c["type"]: c for c in status.get("conditions", []) if c.get("observedGeneration") == generation}
    if not {"Synced", "Ready"} <= conditions.keys():
        return False
    if expected == "Conflict":
        if any(conditions[key]["status"] != "False" or conditions[key]["reason"] != "Conflict"
               for key in ("Synced", "Ready")):
            return False
        if any(status.get(key) for key in ("path", "serverID", "openbaoNamespace", "acquired")):
            raise RuntimeError("conflicting policy retained an ownership claim")
    else:
        if any(conditions[key]["status"] != "True" for key in ("Synced", "Ready")):
            return False
        namespace = current["spec"].get("openbaoNamespace", "")
        path = (namespace + "/" if namespace else "") + PATH + current["spec"]["name"]
        if (status.get("acquired") != expected or status.get("path") != path or
                status.get("openbaoNamespace", "") != namespace or not status.get("serverID")):
            raise RuntimeError("ready policy has an incorrect acquisition, namespace, path or server binding")
    return True


def wait(obj, expected):
    name = obj["metadata"]["name"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        current = json.loads(lab.kube("-n", lab.NAMESPACE, "get", "passwordpolicies.sys.obco.dev", name, "-o", "json"))
        if settled(current, expected):
            return current
        time.sleep(1)
    raise RuntimeError(f"{name} did not reach {expected}")


def check(bao, token, scope, obj, *, absent=False):
    code, response = bao.request(scope, "GET", PATH + obj["spec"]["name"], token=token)
    lab.expect(code, 404 if absent else 200, scope + " password policy")
    if not absent and response["data"]["policy"] != obj["spec"]["policy"]:
        raise RuntimeError(f"unexpected policy contents in {scope}")


def repair_under_contention(bao, token, pairs):
    pending = {}
    for scope, (owner, _) in pairs.items():
        path = PATH + owner["spec"]["name"]
        drift = re.sub(r"^length = [0-9]+", "length = 48", owner["spec"]["policy"])
        if any(drift == obj["spec"]["policy"] for obj in pairs[scope]):
            raise ValueError("drift must differ from both requested policies")
        code, _ = bao.request(scope, "POST", path, {"policy": drift}, token)
        lab.expect(code, 204, scope + " inject policy drift")
        pending[scope] = (path, drift)

    deadline = time.monotonic() + 120
    while pending:
        for scope, (path, drift) in list(pending.items()):
            code, response = bao.request(scope, "GET", path, token=token)
            lab.expect(code, 200, scope + " drift readback")
            policy = response["data"]["policy"]
            if policy == pairs[scope][0]["spec"]["policy"]:
                del pending[scope]
            elif policy != drift:
                raise RuntimeError(f"{scope}: unexpected writer during drift repair")
        if pending:
            if time.monotonic() >= deadline:
                raise RuntimeError("unrepaired policies in " + ", ".join(pending))
            time.sleep(2)


def refuse_orphan(bao, token, owner, contender):
    strict = copy.deepcopy(contender)
    strict["spec"]["creationPolicy"] = "Create"
    create(strict)
    wait(strict, "Conflict")
    check(bao, token, "root", owner)
    delete(strict)
    check(bao, token, "root", owner)


def split_claims(pair, items):
    by_name = {item["metadata"]["name"]: item for item in items}
    first, second = [by_name.get(obj["metadata"]["name"]) for obj in pair]
    if not first or not second:
        return None
    winners = [settled(item, "Created") for item in (first, second)]
    if all(winners):
        raise RuntimeError("two resources acquired the same password policy")
    if winners[0] and settled(second, "Conflict"):
        return pair
    if winners[1] and settled(first, "Conflict"):
        return pair[::-1]
    return None


def race_claims(bao, token, scope, templates):
    pair = copy.deepcopy(templates)
    target = "comet-theta-" + secrets.token_hex(5)
    for obj in pair:
        obj["metadata"]["name"] += "-race"
        obj["metadata"]["labels"] = {"obco.dev/claim-test": target}
        obj["spec"].update(name=target, creationPolicy="Create", deletionPolicy="Delete")
    check(bao, token, scope, pair[0], absent=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(create, pair))

    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        listing = lab.kube("-n", lab.NAMESPACE, "get", "passwordpolicies.sys.obco.dev",
                           "-l", "obco.dev/claim-test=" + target, "-o", "json")
        result = split_claims(pair, json.loads(listing)["items"])
        if result:
            break
        time.sleep(1)
    else:
        raise RuntimeError(f"{scope}: expected one owner and one conflict")

    owner, loser = result
    check(bao, token, scope, owner)
    updated = re.sub(r"^length = [0-9]+", "length = 50", loser["spec"]["policy"])
    lab.kube("-n", lab.NAMESPACE, "patch", "passwordpolicies.sys.obco.dev", loser["metadata"]["name"],
             "--type=merge", "-p", json.dumps({"spec": {"policy": updated}}))
    wait(loser, "Conflict")
    check(bao, token, scope, owner)
    delete(loser)
    wait(owner, "Created")
    check(bao, token, scope, owner)
    delete(owner)
    check(bao, token, scope, owner, absent=True)
    print(f"{scope}: {owner['metadata']['name']} won the concurrent claim for {target}")


def exercise(bao, token):
    connection, pairs = fixtures()
    create(connection)
    lab.kube("-n", lab.NAMESPACE, "wait", "baoconnection", connection["metadata"]["name"],
             "--for=condition=Ready", "--timeout=180s")
    namespaces = [lab.cr("BaoNamespace", "lab-" + scope, {"name": "lab-" + scope, "creationPolicy": "Create",
                                                           "deletionPolicy": "Delete"})
                  for scope in SCOPES[1:]]
    for namespace in namespaces:
        namespace["metadata"]["annotations"] = {"obco.dev/allow-destructive-delete": "true"}
        create(namespace)
    lab.wait_ready(namespaces)
    for scope, (owner, _) in pairs.items():
        check(bao, token, scope, owner, absent=True)
        create(owner)
    owners = {scope: wait(owner, "Created") for scope, (owner, _) in pairs.items()}
    for scope, (owner, contender) in pairs.items():
        check(bao, token, scope, owner)
        create(contender)
        wait(contender, "Conflict")
        check(bao, token, scope, owner)
    repair_under_contention(bao, token, pairs)
    for scope, (owner, contender) in pairs.items():
        wait(contender, "Conflict")
        check(bao, token, scope, owner)
        delete(contender)
        wait(owner, "Created")
        check(bao, token, scope, owner)
        print(f"{scope}: deleting the unacquired policy preserved the owner")

    remaining = dict(pairs)
    for scope, (owner, contender) in pairs.items():
        if scope == "root":
            delete(owner)
            check(bao, token, scope, owner)
            refuse_orphan(bao, token, owner, contender)
            create(contender)
        else:
            create(contender)
            waiting = wait(contender, "Conflict")
            delete(owner)
        adopted = wait(contender, "Adopted")
        if scope != "root" and adopted["metadata"]["uid"] != waiting["metadata"]["uid"]:
            raise RuntimeError("handoff replaced the waiting contender")
        if adopted["status"]["serverID"] != owners[scope]["status"]["serverID"]:
            raise RuntimeError("connections resolved to different OpenBao servers")
        check(bao, token, scope, contender)
        delete(contender)
        check(bao, token, scope, owner, absent=True)
        del remaining[scope]
        for sibling, (other, _) in remaining.items():
            check(bao, token, sibling, other)
        print(f"{scope}: orphan adoption and deletion succeeded")
    for scope, pair in pairs.items():
        race_claims(bao, token, scope, pair)
    for namespace in namespaces:
        delete(namespace)
    delete(connection)


if __name__ == "__main__":
    with lab.forward("openbao", "openbao-active", 8200) as port:
        exercise(lab.Bao(port), lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"])
