"""Offline regression checks for the disposable broker profile."""
import re
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import exercise as mq


class ChannelClosed(Exception):
    def __init__(self, code):
        self.reply_code = code


class Refused(Exception):
    pass


PIKA = SimpleNamespace(exceptions=SimpleNamespace(ChannelClosedByBroker=ChannelClosed,
                                                ProbableAuthenticationError=Refused))


class RabbitMQTests(unittest.TestCase):
    def test_scoped_templates(self):
        for tenant in mq.lab.TENANTS:
            objects = mq.resources(tenant)
            self.assertEqual(len(objects), 8)
            for obj in objects:
                self.assertEqual(obj["metadata"]["name"], "comet-" + tenant)
                self.assertEqual(obj["spec"].get("openbaoNamespace"), None if tenant == "root" else "lab-" + tenant)
            specs = {o["kind"]: o["spec"] for o in objects}
            config = specs["RabbitMQConfig"]
            self.assertTrue(config["verifyConnection"])
            self.assertNotIn("password", config)
            self.assertEqual(config["passwordPolicy"], specs["PasswordPolicy"]["name"])
            self.assertEqual(specs["KubernetesAuthRole"]["boundServiceAccountNames"], ["comet-" + tenant])
            permissions = specs["RabbitMQRole"]["vhostTopics"]["/"]["amq.topic"]
            for pattern in permissions.values():
                for peer in mq.lab.TENANTS:
                    self.assertEqual(bool(re.search(pattern, f"comet-{peer}-events")), peer == tenant)

    def test_independent_readback_detects_dropped_topics(self):
        bao = Mock()
        spec = next(o["spec"] for o in mq.resources("alpha") if o["kind"] == "RabbitMQRole")
        bao.request.side_effect = [(200, {"data": {"ttl": 300, "max_ttl": 900}}),
                                   (200, {"data": {"tags": "pilot", "vhosts": spec["vhosts"], "vhost_topics": {}}})]
        with self.assertRaisesRegex(RuntimeError, "permissions mismatch"):
            mq.verify_config(bao, "alpha", object())

    def test_only_access_refused_counts_as_denial(self):
        mq.denied(PIKA, Mock(side_effect=ChannelClosed(403)))
        for operation in (Mock(), Mock(side_effect=ChannelClosed(404))):
            with self.assertRaises(RuntimeError):
                mq.denied(PIKA, operation)

    def test_topic_controls_require_delivery_and_deny_each_peer(self):
        connection = Mock()
        channel = connection.channel.return_value
        channel.basic_get.return_value = (None, None, b"probe")
        channel.basic_publish.side_effect = [None, ChannelClosed(403), ChannelClosed(403)]
        channel.queue_bind.side_effect = [None, ChannelClosed(403), ChannelClosed(403)]
        mq.topics(PIKA, connection, "beta")
        expected = ["comet-beta-events", "comet-root-events", "comet-alpha-events"]
        self.assertEqual([call.args[1] for call in channel.basic_publish.call_args_list], expected)
        self.assertEqual([call.args[2] for call in channel.queue_bind.call_args_list], expected)
        channel.basic_publish.side_effect = channel.queue_bind.side_effect = None
        channel.basic_get.return_value = (None, None, None)
        with self.assertRaisesRegex(RuntimeError, "did not deliver"):
            mq.topics(PIKA, connection, "beta")

    def test_reconnect_uses_a_fresh_listener(self):
        from contextlib import nullcontext
        pika = MagicMock()
        account = {"username": "pilot", "password": object()}
        with patch.object(mq.lab, "forward", side_effect=[nullcontext(1111), nullcontext(2222)]):
            for phase in ("initial login", "renewal"):
                with mq.connect(pika, account, phase):
                    pass
        self.assertEqual([call.args[:2] for call in pika.ConnectionParameters.call_args_list],
                         [("127.0.0.1", 1111), ("127.0.0.1", 2222)])

    def test_revocation_requires_authentication_failure(self):
        with patch.object(mq, "connect") as connect:
            with self.assertRaisesRegex(RuntimeError, "still accepted"):
                mq.verify_revoked(PIKA, {})
            connect.side_effect = Refused("ACCESS_REFUSED")
            mq.verify_revoked(PIKA, {})
            connect.side_effect = Refused("timeout")
            with self.assertRaisesRegex(RuntimeError, "ambiguous"):
                mq.verify_revoked(PIKA, {})

    def test_probe_failure_revokes_both_leases_and_token(self):
        bao = Mock()
        replies = [(200, {"auth": {"client_token": object()}}), (403, {}), (403, {})]
        ids = [mq.CREDS + "/gamma", mq.CREDS + "/theta"]
        for lease in ids:
            replies.append((200, {"lease_id": lease, "lease_duration": 300, "renewable": True,
                                  "data": {"username": "comet-root-pilot-" + lease.split("/")[-1],
                                           "password": "x" * 40}}))
        replies.extend([(204, {})] * 3)
        bao.request.side_effect = replies
        with patch.object(mq.lab, "kube"), patch.object(mq, "verify_config"), \
                patch.object(mq, "connect", return_value=MagicMock()), \
                patch.object(mq, "topics", side_effect=RuntimeError("probe failed")):
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                mq.exercise(PIKA, bao, "root", object())
        calls = bao.request.call_args_list
        self.assertEqual([c.args[3]["lease_id"] for c in calls if c.args[2] == "sys/leases/revoke"], ids[::-1])
        self.assertEqual(calls[-1].args[2], "auth/token/revoke-self")
