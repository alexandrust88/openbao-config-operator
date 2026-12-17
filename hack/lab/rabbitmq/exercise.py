"""Issue RabbitMQ accounts through operator-managed OpenBao roles in a disposable kind lab."""
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import secrets
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import identity as lab

SOURCE = lab.ROOT / "examples/kind/rabbitmq"
CREDS = "comet/creds/pilot"


def manifests(*paths):
    return json.loads(subprocess.check_output([lab.ROOT / "bin/yq", "ea", "-o=json", "[.]", *paths]))


def resources(tenant):
    objects = manifests(SOURCE / "broker-access.yaml", SOURCE / "workload.yaml")
    objects = json.loads(json.dumps(objects).replace("comet-root", "comet-" + tenant))
    for obj in objects:
        obj["metadata"]["namespace"] = lab.NAMESPACE
        spec = obj["spec"]
        spec["connectionRef"]["name"] = lab.CONNECTION
        if tenant != "root":
            spec["openbaoNamespace"] = "lab-" + tenant
        if obj["kind"] == "RabbitMQConfig":
            spec["connectionURI"] = f"http://comet.{lab.NAMESPACE}.svc:15672"
        elif obj["kind"] == "KubernetesAuthRole":
            spec["boundServiceAccountNamespaces"] = [lab.NAMESPACE]
    return objects


def deploy():
    account = lab.secret("comet-admin", lab.NAMESPACE, {"password": secrets.token_hex(32)})
    lab.kube("create", "-f", "-", data=json.dumps(account))
    lab.kube("-n", lab.NAMESPACE, "create", "-f", "-", data=json.dumps({
        "apiVersion": "v1", "kind": "List", "items": manifests(HERE / "broker.yaml")}))
    lab.kube("-n", lab.NAMESPACE, "rollout", "status", "deployment/comet", "--timeout=240s")
    namespaces = [lab.cr("BaoNamespace", "lab-" + t, {"name": "lab-" + t}) for t in lab.TENANTS[1:]]
    lab.apply(namespaces)
    lab.wait_ready(namespaces)
    lab.apply([lab.obj("ServiceAccount", "comet-" + t, automountServiceAccountToken=False) for t in lab.TENANTS])
    objects = [obj for tenant in lab.TENANTS for obj in resources(tenant)]
    prerequisites = {"SecretsMount", "PasswordPolicy", "AuthMount", "ACLPolicy"}
    for first in (True, False):
        group = [o for o in objects if (o["kind"] in prerequisites) == first]
        lab.apply(group)
        lab.wait_ready(group)


def verify_config(bao, tenant, admin):
    def read(path):
        status, response = bao.request(tenant, "GET", "comet/" + path, token=admin)
        lab.expect(status, 200, "RabbitMQ " + path)
        return response["data"]

    if read("config/lease") != {"ttl": 300, "max_ttl": 900}:
        raise RuntimeError("RabbitMQ lease configuration mismatch")
    spec = next(o["spec"] for o in resources(tenant) if o["kind"] == "RabbitMQRole")
    if read("roles/pilot") != {"tags": ",".join(spec["tags"]), "vhosts": spec["vhosts"],
                              "vhost_topics": spec["vhostTopics"]}:
        raise RuntimeError("RabbitMQ role permissions mismatch")


@contextmanager
def workload(bao, tenant):
    jwt = lab.kube("-n", lab.NAMESPACE, "create", "token", "comet-" + tenant,
                   "--audience=openbao", "--duration=15m").strip()
    status, response = bao.request(tenant, "POST", "auth/comet-k8s/login", {"role": "pilot", "jwt": jwt})
    lab.expect(status, 200, "RabbitMQ workload authentication")
    token = response["auth"]["client_token"]
    try:
        for peer in lab.TENANTS:
            if peer != tenant:
                lab.expect(bao.request(peer, "GET", CREDS, token=token)[0], 403, "foreign credential issuance")
        yield token
    finally:
        lab.expect(bao.request(tenant, "POST", "auth/token/revoke-self", {}, token)[0], 204, "revoke workload")


@contextmanager
def issued(bao, tenant, token, admin):
    status, response = bao.request(tenant, "GET", CREDS, token=token)
    lab.expect(status, 200, "RabbitMQ account issuance")
    lease = response["lease_id"]
    if not lease.startswith(CREDS + "/"):
        raise RuntimeError("unexpected RabbitMQ lease path")
    try:
        data = response["data"]
        if (not response["renewable"] or not 0 < response["lease_duration"] <= 300
                or not data["username"].startswith(f"comet-{tenant}-pilot-")
                or len(data["password"]) != 40 or not data["password"].isalnum()):
            raise RuntimeError("invalid RabbitMQ lease, username template or password policy")
        yield lease, data
    finally:
        status, _ = bao.request(tenant, "POST", "sys/leases/revoke", {"lease_id": lease, "sync": True}, admin)
        lab.expect(status, 204, "revoke RabbitMQ lease")


@contextmanager
def connect(pika, account, phase):
    # A broker disconnect can terminate kubectl port-forward. Do not reuse its listener.
    with lab.forward(lab.NAMESPACE, "comet", 5672) as port:
        params = pika.ConnectionParameters(
            "127.0.0.1", port, credentials=pika.PlainCredentials(account["username"], account["password"]),
            socket_timeout=10, blocked_connection_timeout=15)
        try:
            connection = pika.BlockingConnection(params)
        except pika.exceptions.ProbableAuthenticationError:
            raise
        except pika.exceptions.AMQPConnectionError as err:
            raise RuntimeError(f"AMQP connection failed during {phase} ({type(err).__name__})") from None
        with connection:
            yield connection


def denied(pika, operation):
    try:
        operation()
    except pika.exceptions.ChannelClosedByBroker as error:
        if error.reply_code == 403:
            return
    raise RuntimeError("expected RabbitMQ ACCESS_REFUSED for foreign topic")


def topics(pika, connection, tenant):
    queue = f"comet-{tenant}-" + secrets.token_hex(6)
    topic = f"comet-{tenant}-events"
    channel = connection.channel()
    channel.queue_declare(queue=queue, exclusive=True)
    channel.queue_bind(queue, "amq.topic", topic)
    channel.confirm_delivery()
    channel.basic_publish("amq.topic", topic, b"probe", mandatory=True)
    if channel.basic_get(queue, auto_ack=True)[2] != b"probe":
        raise RuntimeError("RabbitMQ did not deliver the tenant message")
    for peer in lab.TENANTS:
        if peer != tenant:
            foreign = f"comet-{peer}-events"
            channel = connection.channel()
            denied(pika, lambda: channel.queue_bind(queue, "amq.topic", foreign))
            channel = connection.channel()
            channel.confirm_delivery()
            denied(pika, lambda: channel.basic_publish("amq.topic", foreign, b"probe"))


def verify_revoked(pika, account):
    try:
        with connect(pika, account, "revocation check"):
            raise RuntimeError("revoked RabbitMQ account still accepted")
    except pika.exceptions.ProbableAuthenticationError as error:
        if "ACCESS_REFUSED" not in str(error):
            raise RuntimeError("ambiguous RabbitMQ authentication failure") from None


def exercise(pika, bao, tenant, admin):
    verify_config(bao, tenant, admin)
    with workload(bao, tenant) as token, issued(bao, tenant, token, admin) as (other_lease, other):
        with issued(bao, tenant, token, admin) as (lease, account):
            if lease == other_lease or account["username"] == other["username"]:
                raise RuntimeError("RabbitMQ issuance reused a lease or identity")
            with connect(pika, account, "initial login") as connection:
                topics(pika, connection, tenant)
            status, reply = bao.request(tenant, "POST", "sys/leases/renew", {"lease_id": lease, "increment": 300}, admin)
            lab.expect(status, 200, "renew RabbitMQ lease")
            if reply["lease_id"] != lease or reply["lease_duration"] <= 0:
                raise RuntimeError("invalid RabbitMQ renewal")
            with connect(pika, account, "renewal"):
                pass
        verify_revoked(pika, account)
        with connect(pika, other, "independent lease") as connection:
            topics(pika, connection, tenant)
    print(f"{tenant}: RabbitMQ topic isolation, independent leases, renewal and revocation passed")


if __name__ == "__main__":
    import pika

    logging.getLogger("pika").setLevel(logging.CRITICAL + 1)
    try:
        deploy()
        admin = lab.read_secret("lab-bootstrap", lab.NAMESPACE)["token"]
        with lab.forward("openbao", "openbao-active", 8200) as api:
            for tenant in lab.TENANTS:
                exercise(pika, lab.Bao(api), tenant, admin)
    except (pika.exceptions.AMQPError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(f"RabbitMQ lab failed ({type(error).__name__}), details withheld") from None
