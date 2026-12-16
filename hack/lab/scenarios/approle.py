"""Exercise operator-delivered and response-wrapped AppRole credentials."""

import identity as lab

SCOPES = ("root", "kestrel")
ROLE = "auth/sparrow/role/courier"
LOGIN = "auth/sparrow/login"
SELF = "auth/token/lookup-self"


def prepare():
    lab.kube("-n", lab.NAMESPACE, "wait", "--for=condition=Ready", "baoconnection/" + lab.CONNECTION, "--timeout=180s")


def reject_login(bao, scope, credentials, reason):
    code, _ = bao.request(scope, "POST", LOGIN, credentials)
    lab.expect(code, 400, f"{scope} {reason}")


def session(bao, scope, credentials):
    code, response = bao.request(scope, "POST", LOGIN, credentials)
    lab.expect(code, 200, f"{scope} AppRole login")
    auth = response["auth"]
    token = auth["client_token"]
    try:
        if auth["policies"] != ["sparrow-session"]:
            raise RuntimeError(f"{scope} unexpected AppRole policies")
        lab.expect(bao.request(scope, "GET", SELF, token=token)[0], 200, "read own session")
        lab.expect(bao.request(scope, "GET", ROLE, token=token)[0], 403, "role administration denied")
    finally:
        lab.expect(bao.request(scope, "POST", "auth/token/revoke-self", {}, token)[0], 204, "revoke own session")
    lab.expect(bao.request(scope, "GET", SELF, token=token)[0], 403, "revoked session denied")


def wrapped(bao, scope, admin, role_id):
    code, response = bao.request(scope, "POST", ROLE + "/secret-id", {}, admin, wrap_ttl="60s")
    lab.expect(code, 200, "wrap SecretID")
    if response.get("data") or not response.get("wrap_info", {}).get("token"):
        raise RuntimeError("expected only a wrapping token")
    wrapper = response["wrap_info"]["token"]
    code, result = bao.request(scope, "POST", "sys/wrapping/unwrap", {}, wrapper)
    lab.expect(code, 200, "unwrap SecretID")
    code, _ = bao.request(scope, "POST", "sys/wrapping/unwrap", {}, wrapper)
    if code not in (400, 403):
        raise RuntimeError(f"{scope} expected wrapping token replay denial, got HTTP {code}")
    data = result["data"]
    if data["secret_id_num_uses"] != 2:
        raise RuntimeError("wrapped SecretID did not inherit the two-use role limit")
    credentials = {"role_id": role_id, "secret_id": data["secret_id"]}
    session(bao, scope, credentials)
    code, _ = bao.request(scope, "POST", ROLE + "/secret-id-accessor/destroy",
                          {"secret_id_accessor": data["secret_id_accessor"]}, admin)
    lab.expect(code, 204, "destroy SecretID before second use")
    reject_login(bao, scope, credentials, "revoked SecretID denied")


def test():
    lab.wait_ready([lab.obj(kind, "sparrow-" + scope, api="auth.obco.dev/v1alpha1")
                    for scope in SCOPES for kind in ("AppRole", "AppRoleSecretID")])
    admin = lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"]
    with lab.forward("openbao", "openbao-active", 8200) as port:
        bao = lab.Bao(port)
        for scope, foreign in zip(SCOPES, reversed(SCOPES)):
            output = lab.read_secret("sparrow-" + scope + "-login", lab.NAMESPACE)
            credentials = {k: output[k] for k in ("role_id", "secret_id")}
            reject_login(bao, foreign, credentials, "foreign credentials denied")
            session(bao, scope, credentials)
            reject_login(bao, scope, credentials, "consumed SecretID denied")
            wrapped(bao, scope, admin, output["role_id"])
            print(f"{scope} AppRole single-use, isolation, wrapping and revocation passed")
