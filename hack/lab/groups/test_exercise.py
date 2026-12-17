"""Offline checks for high-cardinality OIDC fixtures and the failure conditions."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import exercise as e


class Groups(unittest.TestCase):
    def setUp(self):
        self.templates = e.manifests(*(e.EXAMPLES / f for f in ("oidc.yaml", "membership.yaml", "access.yaml")))
        self.values = dict.fromkeys((*e.lab.TENANTS, "client-secret"), "fixture")

    def test_restart_mounts_new_realm(self):
        names = set()
        for reduced in (False, True):
            kube = Mock()
            e.keycloak(kube, self.values, reduced)
            seed, rollout = kube.apply.call_args_list
            name = seed.args[0][0]["metadata"]["name"]
            names.add(name)
            volumes = rollout.args[0][0]["spec"]["template"]["spec"]["volumes"]
            realm, = [v for v in volumes if v["name"] == "realm"]
            self.assertEqual(realm["secret"]["secretName"], name)
        self.assertEqual(len(names), 2)

    def test_scoped_realms_and_aliases(self):
        initial, removed = (e.realm(self.values, drop) for drop in (False, True))
        self.assertEqual(len(initial["groups"]), 900)
        self.assertEqual(initial["groups"], removed["groups"])
        seen = set()
        for tenant, before, after in zip(e.lab.TENANTS, initial["users"], removed["users"]):
            self.assertEqual(before["id"], after["id"])
            self.assertEqual(before["groups"][:-1], after["groups"])
            self.assertEqual(len(before["groups"]), 300)
            objects = e.resources(tenant, self.templates)
            identity_keys = {(item["kind"], item["metadata"]["name"]) for item in e.lab.tenant_objects(tenant)}
            for obj in objects:
                key = (obj["kind"], obj["metadata"]["name"])
                self.assertNotIn(key, seen)
                self.assertNotIn(key, identity_keys)
                seen.add(key)
                self.assertEqual(obj["spec"].get("openbaoNamespace"), None if tenant == "root" else "lab-" + tenant)
            aliases = [o["spec"] for o in objects if o["kind"] == "IdentityGroupAlias"]
            self.assertEqual(["/" + a["aliasName"] for a in aliases], before["groups"])
            self.assertEqual([a["groupRef"]["name"] for a in aliases], e.group_names(tenant))
            subject, = [o["spec"]["aliasName"] for o in objects if o["kind"] == "IdentityEntityAlias"]
            self.assertEqual(subject, before["id"])
            membership, = [o["spec"] for o in objects if o["kind"] == "IdentityGroupMembership"]
            self.assertEqual(membership["deletionPolicy"], "Delete")
            revoke = [o["spec"]["name"] for o in objects if o["kind"] == "ACLPolicy"
                      and "auth/token/revoke-self" in o["spec"]["policy"]]
            self.assertEqual(revoke, ["probe-first"])
            selected = membership["memberGroupSelector"]["matchLabels"]
            self.assertEqual([o["spec"]["name"] for o in objects if o["metadata"].get("labels", {}).items()
                              >= selected.items()], e.group_names(tenant))
        self.assertEqual(len(seen), 1842)

    def test_truncation_or_stale_group_is_rejected(self):
        names = e.group_names("root")
        ids = ["id-" + n for n in names]
        status = {("IdentityGroup", n): {"id": value} for n, value in zip(names, ids)}
        status["IdentityGroup", "root-parent"] = {"id": "parent"}
        status["IdentityGroupMembership", "root-parent"] = {"memberGroupIDs": ids}
        status["IdentityEntity", "root-groups"] = {"id": "subject"}
        for removed in (False, True):
            entity = {"direct_group_ids": ids[:-1] if removed else ids, "inherited_group_ids": ["parent"]}
            e.verify_membership(status, "root", {"entity_id": "subject"}, entity, removed)
            with self.assertRaises(RuntimeError):
                e.verify_membership(status, "root", {"entity_id": "subject"}, entity, not removed)
            with self.assertRaisesRegex(RuntimeError, "unexpected inherited"):
                e.verify_membership(status, "root", {"entity_id": "subject"}, entity, removed, attached=False)
            entity["inherited_group_ids"] = []
            e.verify_membership(status, "root", {"entity_id": "subject"}, entity, removed, attached=False)
            with self.assertRaisesRegex(RuntimeError, "unexpected inherited"):
                e.verify_membership(status, "root", {"entity_id": "subject"}, entity, removed)
            entity["direct_group_ids"] = ids[:-2] + ids[:2]
            with self.assertRaises(RuntimeError):
                e.verify_membership(status, "root", {"entity_id": "subject"}, entity, removed)

    def test_detaching_only_revokes_inherited_access(self):
        auth = {"client_token": "fixture", "identity_policies": ["probe-first", "probe-middle", "probe-changed"]}
        bao = Mock()
        allowed = {"first", "middle", "changed"}
        bao.request.side_effect = lambda t, method, path, body, token: (
            200 if path.split("/")[-1] in allowed else 403, {})
        e.check_access(bao, "root", auth, "changed", attached=False)
        allowed.add("shared")
        with self.assertRaises(RuntimeError):
            e.check_access(bao, "root", auth, "changed", attached=False)
        allowed.remove("shared")
        allowed.remove("middle")
        with self.assertRaises(RuntimeError):
            e.check_access(bao, "root", auth, "changed", attached=False)

    def test_restore_even_when_detached_probe_fails(self):
        objects = [obj for t in e.lab.TENANTS for obj in e.resources(t, self.templates)]
        kube = Mock()
        with patch.object(e, "phase", side_effect=RuntimeError("probe failed")), patch.object(e, "reconcile") as apply:
            apply.return_value = {}
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                e.membership_lifecycle(kube, Mock(), self.values, {}, objects, {})
        restored = apply.call_args.args[1]
        self.assertEqual([o["kind"] for o in restored], ["IdentityGroupMembership"] * 3)
        self.assertEqual([o["metadata"]["name"] for o in restored], list(kube.run.call_args.args[4:7]))

    def test_original_sessions_lose_and_regain_inherited_access_before_fresh_login(self):
        objects = [obj for t in e.lab.TENANTS for obj in e.resources(t, self.templates)]
        sessions = {t: object() for t in e.lab.TENANTS}
        attached = False
        probes = []

        def write(tenant, method, path, body, token):
            self.assertIs(token, sessions[tenant])
            marker = path.rsplit("/", 1)[-1]
            probes.append((tenant, marker, attached))
            allowed = marker in ("first", "middle", "changed") or (marker == "shared" and attached)
            return (200 if allowed else 403), {}

        def restore(*args):
            nonlocal attached
            attached = True
            return {}

        def fresh(*args, **kwargs):
            for tenant in e.lab.TENANTS:
                self.assertIn((tenant, "shared", attached), probes)
                self.assertIn((tenant, "last", attached), probes)

        bao = Mock()
        bao.request.side_effect = write
        with patch.object(e, "phase", side_effect=fresh), patch.object(e, "reconcile", side_effect=restore):
            e.membership_lifecycle(Mock(), bao, self.values, {}, objects, sessions)
        self.assertEqual(len(probes), 2 * len(sessions) * 6)

    def test_revocation_requires_denial_on_previously_allowed_path(self):
        for result in (200, 403, 500):
            bao, session = Mock(), object()
            bao.request.side_effect = [(204, {}), (result, {})]
            if result == 403:
                e.revoke(bao, "alpha", session)
            else:
                with self.assertRaises(RuntimeError):
                    e.revoke(bao, "alpha", session)
            first, second = bao.request.call_args_list
            self.assertEqual(first.args[2], "auth/token/revoke-self")
            self.assertEqual(second.args[2], "group-markers/data/first")
            for call in (first, second):
                self.assertIs(call.args[-1], session)

    def test_denial_requires_claim_failure(self):
        with patch.object(e.oidc, "browser_auth", return_value=(400, {"errors": ["invalid_grant"]})):
            with self.assertRaisesRegex(RuntimeError, "binding denial"):
                e.login(Mock(), {}, self.values, "alpha", "beta", "full", deny=True)

    def test_batch_wait_checks_fresh_status(self):
        kube = Mock()
        aliases = [o for o in e.resources("root", self.templates) if o["kind"] == "IdentityGroupAlias"]
        items = copy.deepcopy(aliases)
        for obj in items:
            obj["metadata"]["generation"] = 1
            obj["status"] = {"observedGeneration": 1, "conditions": [
                {"type": c, "status": "True", "observedGeneration": 1} for c in ("Ready", "Synced")]}
        fresh = json.dumps({"items": items})
        without_first = json.dumps({"items": items[1:]})
        items[-1]["status"]["conditions"][1]["observedGeneration"] = 0
        first = json.dumps({"items": items})
        kube.run.side_effect = [first, without_first, fresh]
        with patch.object(e.time, "sleep"):
            self.assertEqual(len(e.reconcile(kube, aliases)), 300)
        self.assertEqual(kube.apply.call_count, 3)
        self.assertEqual(kube.run.call_count, 3)

    def test_marker_permissions_follow_last_group(self):
        for last in ("last", "changed", None):
            allowed = {"first", "middle", "shared"}
            if last:
                allowed.add(last)
            auth = {"client_token": "fixture", "identity_policies": ["probe-" + p for p in allowed]}
            bao = Mock()
            bao.request.side_effect = lambda t, method, path, body, token: (
                200 if path.split("/")[-1] in allowed else 403, {})
            e.check_access(bao, "root", auth, last)
            self.assertEqual(bao.request.call_count, 6)
            bao.request.side_effect = None
            bao.request.return_value = (200, {})
            with self.assertRaises(RuntimeError):
                e.check_access(bao, "root", auth, last)
