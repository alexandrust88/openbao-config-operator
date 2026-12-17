"""Offline checks for the rootless FreeIPA fixture."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import server


class ServerTests(unittest.TestCase):
    def test_only_ldaps_published_on_private_bridge(self):
        gateway = "172.20.0.1"
        command = server.launch("fixture", gateway)
        self.assertIn("--read-only", command)
        self.assertIn("--pull=never", command)
        self.assertIn(server.IMAGE, command)
        self.assertEqual(command[command.index("--volume") + 1], "/data")
        self.assertIn("--network=podman", command)
        self.assertNotIn("--sysctl", command)
        self.assertEqual(command[command.index("--secret") + 1],
                         "fixture,target=/data/ipa-server-install-options,mode=0400")
        self.assertNotIn("--privileged", command)
        self.assertNotIn("/sys/fs/cgroup", " ".join(command))
        self.assertRegex(server.IMAGE, r"@sha256:[0-9a-f]{64}$")
        self.assertEqual(command.count("--publish"), 1)
        self.assertEqual(command[command.index("--publish") + 1], gateway + ":1636:636")
        service, slices, *_ = server.objects(gateway, "fixture", {}, "fixture")
        self.assertEqual(slices["metadata"]["labels"]["kubernetes.io/service-name"], service["metadata"]["name"])
        self.assertEqual(slices["endpoints"][0]["addresses"], [gateway])
        self.assertEqual(slices["ports"][0]["port"], service["spec"]["ports"][0]["targetPort"])
        self.assertEqual(service["spec"]["ports"][0]["port"], 636)
        self.assertEqual(server.HOST, "ipa.demo.svc")

    def test_pull_precedes_namespace_and_credentials(self):
        with patch.object(server.sys, "argv", ["server.py", "up"]), patch.object(os, "getuid", return_value=1000), \
                patch.object(server, "bridge", return_value="172.20.0.1"), patch.object(server.lab, "kube") as kube, \
                patch.object(server, "run", side_effect=["true", RuntimeError("pull failed")]) as run, \
                patch.object(server, "provision") as provision:
            with self.assertRaisesRegex(RuntimeError, "pull failed"):
                server.main()
        run.assert_called_with("podman", "pull", "--retry=3", server.IMAGE, timeout=300)
        kube.assert_called_once_with("get", "namespace", server.lab.NAMESPACE)
        provision.assert_not_called()

    def test_failed_commands_report_only_safe_categories(self):
        for diagnostic, category in (("no space left on device", "storage"), ("Too Many Requests", "rate limit"),
                                     ("address already in use", "port conflict"), ("permission denied", "permissions"),
                                     ("i/o timeout", "network"), ("unknown reason", "unclassified")):
            result = subprocess.CompletedProcess([], 125, "private output", "private detail: " + diagnostic)
            with patch.object(subprocess, "run", return_value=result), self.assertRaises(RuntimeError) as caught:
                server.run("podman", "run", "private argument", data="private input")
            self.assertEqual(str(caught.exception), f"podman run failed (exit 125, {category})")
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 300)), \
                self.assertRaisesRegex(RuntimeError, "^podman pull timed out$"):
            server.run("podman", "pull", server.IMAGE, timeout=300)

    def test_readiness_waits_for_systemd_then_checks_bridge_tls(self):
        starting = subprocess.CompletedProcess([], 1, "starting")
        ready = subprocess.CompletedProcess([], 0, "running")
        with patch.object(server, "run", side_effect=["running", "running", "fixture"]), \
                patch.object(subprocess, "run", side_effect=[starting, ready]) as check, \
                patch.object(server.time, "sleep") as sleep, \
                patch.object(server.socket, "create_connection") as connect, \
                patch.object(server.ssl, "create_default_context") as tls:
            self.assertEqual(server.wait_ready("fixture", "172.20.0.1"), "fixture\n")
            self.assertEqual(check.call_count, 2)
            sleep.assert_called_once_with(5)
            connect.assert_called_once_with(("172.20.0.1", 1636), timeout=5)
            tls.assert_called_once_with(cadata="fixture\n")
            tls.return_value.wrap_socket.assert_called_once_with(
                connect.return_value.__enter__.return_value, server_hostname=server.HOST)

    def test_degraded_server_stops_before_provisioning(self):
        with patch.object(server, "run", return_value="running"), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "degraded")), \
                self.assertRaisesRegex(RuntimeError, "degraded"):
            server.wait_ready("fixture", "172.20.0.1")

    def test_reject_invalid_bridge(self):
        with patch.object(server.lab, "kube"), patch.object(server, "run", return_value="8.8.8.8"):
            with self.assertRaises(RuntimeError):
                server.bridge("fixture")

    def test_only_test_accounts_enter_cluster(self):
        with patch.object(server, "run") as run, patch.object(server, "wait_ready", return_value="fixture"), \
                patch.object(server.lab, "apply") as apply:
            server.provision("fixture", "172.20.0.1")
        options = run.call_args_list[0].kwargs["data"].splitlines()
        for option in options:
            value = option.split("=", 1)[1]
            self.assertNotIn(value, str(apply.call_args))
            for call in run.call_args_list:
                self.assertNotIn(value, str(call.args))
        users = apply.call_args.args[0][-2]["stringData"]
        self.assertEqual(set(users), {scope + "-" + role for scope in ("root", "alpha", "beta")
                                      for role in ("admin", "subadmin", "namespace-admin", "developer")})
        self.assertEqual(len(set(users.values())), 12)
        self.assertEqual(len(run.call_args.kwargs["data"].splitlines()), 14)

    def test_seed_resets_password_expiry_and_excludes_reader_from_teams(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "date").write_text("#!/bin/bash\necho 20300101000000Z\n")
            (path / "date").chmod(0o700)
            for cmd in ("ipa", "kinit", "kdestroy"):
                stub = path / cmd
                stub.write_text('#!/bin/bash\nif [[ "$1" == user-add || "$1" == admin ]]; then cat >/dev/null; fi\necho "$@"\n')
                stub.chmod(0o700)
            result = subprocess.run(["bash", Path(server.__file__).with_name("seed.sh")], check=True,
                                    input="fixture\nfederation example\nalpha-admin example\n", text=True,
                                    capture_output=True, env=dict(os.environ, PATH=temp + ":" + os.environ["PATH"]))
        self.assertEqual(result.stdout.count("--password-expiration="), 2)
        self.assertNotIn("team-federation", result.stdout)
        self.assertIn("group-add-member team-alpha-admin --users=alpha-admin", result.stdout)
        self.assertNotIn("example", result.stdout)

    def test_cleanup_retries_transient_podman_removal_failure(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(server, "run") as run, patch.object(server.time, "sleep"):
            name = "obco-ipa-" + "0" * 24
            state = Path(temp, "freeipa-id")
            state.write_text(name)
            run.side_effect = [RuntimeError("busy"), None, None]
            server.cleanup(state)
            self.assertEqual(run.call_args_list[0], run.call_args_list[1])
            run.assert_called_with("podman", "secret", "rm", "--ignore", name)
            self.assertFalse(state.exists())

    @patch.object(server.time, "sleep", return_value=None)
    def test_cleanup_retries_container_without_retaining_its_secret(self, _sleep):
        with tempfile.TemporaryDirectory() as temp, patch.object(server, "run") as run:
            name = "obco-ipa-" + "0" * 24
            state = Path(temp, "freeipa-id")
            state.write_text(name)
            run.side_effect = [RuntimeError("busy"), RuntimeError("busy"), None, None, None]
            with self.assertRaisesRegex(RuntimeError, "busy"):
                server.cleanup(state)
            run.assert_called_with("podman", "secret", "rm", "--ignore", name)
            self.assertTrue(state.exists())
            server.cleanup(state)
            self.assertFalse(state.exists())

    def test_cleanup_rejects_unowned_resources(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(server, "run") as run:
            state = Path(temp, "freeipa-id")
            state.write_text("unrelated")
            with self.assertRaises(RuntimeError):
                server.cleanup(state)
            run.assert_not_called()
            state.write_text("obco-ipa-" + "0" * 24)
            server.cleanup(state)
            server.cleanup(state)
            self.assertEqual(run.call_count, 2)
            self.assertFalse(state.exists())
