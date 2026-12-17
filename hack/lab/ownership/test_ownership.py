"""Offline checks for the live duplicate-ownership assertions."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import exercise


def current(obj, state):
    item = copy.deepcopy(obj)
    item["metadata"]["generation"] = 2
    namespace = item["spec"].get("openbaoNamespace", "")
    item["status"] = {"conditions": [
        {"type": key, "status": "False" if state == "Conflict" else "True",
         "reason": state, "observedGeneration": 2} for key in ("Ready", "Synced")]}
    if state != "Conflict":
        path = (namespace + "/" if namespace else "") + exercise.PATH + item["spec"]["name"]
        item["status"].update(openbaoNamespace=namespace, serverID="server", path=path, acquired=state)
    return item


class OwnershipTests(unittest.TestCase):
    def test_connections_must_be_distinct(self):
        with patch.object(exercise.lab, "CONNECTION", "ownership-secondary"), self.assertRaises(ValueError):
            exercise.fixtures()

    @classmethod
    def setUpClass(cls):
        cls.connection, cls.pairs = exercise.fixtures()

    def test_shared_path_split_scopes_and_connections(self):
        names, policies, targets = set(), set(), set()
        for scope, (owner, contender) in self.pairs.items():
            first, second = owner["spec"], contender["spec"]
            self.assertEqual(first["connectionRef"]["name"], exercise.lab.CONNECTION)
            self.assertEqual(second["connectionRef"]["name"], self.connection["metadata"]["name"])
            self.assertNotEqual(first["connectionRef"], second["connectionRef"])
            self.assertEqual((first["deletionPolicy"], second["deletionPolicy"]), ("Orphan", "Delete"))
            for obj in (owner, contender):
                self.assertEqual(obj["spec"]["creationPolicy"], "CreateOrAdopt")
                self.assertEqual(obj["spec"].get("openbaoNamespace"), None if scope == "root" else "lab-" + scope)
                names.add(obj["metadata"]["name"])
                policies.add(obj["spec"]["policy"])
                targets.add(obj["spec"]["name"])
        self.assertEqual((len(names), len(policies), len(targets)), (6, 6, 1))
        self.assertRegex(targets.pop(), "^falcon-gamma-[a-f0-9]{10}$")

    def test_conflict_requires_current_conditions_and_no_claim(self):
        contender = self.pairs["ownership-alpha"][1]
        obj = current(contender, "Conflict")
        self.assertTrue(exercise.settled(obj, "Conflict"))
        for key in ("serverID", "path", "openbaoNamespace", "acquired"):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                exercise.settled({**obj, "status": {**obj["status"], key: "unexpected"}}, "Conflict")
        obj["status"]["conditions"][0]["observedGeneration"] = 1
        self.assertFalse(exercise.settled(obj, "Conflict"))

    def test_adoption_cannot_pass_as_recreation_or_foreign_claim(self):
        obj = current(self.pairs["ownership-beta"][1], "Adopted")
        self.assertTrue(exercise.settled(obj, "Adopted"))
        with self.assertRaises(RuntimeError):
            exercise.settled(obj, "Created")
        obj["status"]["openbaoNamespace"] = "lab-ownership-alpha"
        with self.assertRaises(RuntimeError):
            exercise.settled(obj, "Adopted")

    def test_absence_and_contents_are_checked_against_openbao(self):
        owner, contender = self.pairs["root"]
        bao = Mock()
        bao.request.return_value = (200, {"data": {"policy": contender["spec"]["policy"]}})
        with self.assertRaises(RuntimeError):
            exercise.check(bao, "fixture", "root", owner)
        bao.request.return_value = (403, {})
        with self.assertRaises(RuntimeError):
            exercise.check(bao, "fixture", "root", owner, absent=True)
        bao.request.return_value = (404, {})
        exercise.check(bao, "fixture", "root", owner, absent=True)

    def test_drift_repaired_by_owner_in_every_namespace(self):
        changed = {}

        def request(scope, method, path, data=None, token=None):
            owner, _ = self.pairs[scope]
            self.assertEqual(path, exercise.PATH + owner["spec"]["name"])
            if method == "POST":
                changed[scope] = data
                return 204, {}
            return 200, {"data": changed.pop(scope, {"policy": owner["spec"]["policy"]})}

        bao = Mock()
        bao.request.side_effect = request
        with patch.object(exercise.time, "sleep") as sleep:
            exercise.repair_under_contention(bao, "fixture", self.pairs)
        sleep.assert_called_once()
        self.assertEqual(bao.request.call_count, 3 * len(self.pairs))

    def test_drift_rejects_wrong_writer_and_stalled_repair(self):
        owner, contender = self.pairs["root"]
        bao = Mock()
        bao.request.side_effect = [(204, {}), (200, {"data": contender["spec"]})]
        with self.assertRaisesRegex(RuntimeError, "unexpected writer"):
            exercise.repair_under_contention(bao, "fixture", {"root": (owner, contender)})
        injected = bao.request.call_args_list[0].args[3]
        bao.request.side_effect = [(204, {}), (200, {"data": injected})]
        with patch.object(exercise.time, "monotonic", side_effect=[0, 121]), self.assertRaisesRegex(RuntimeError, "unrepaired"):
            exercise.repair_under_contention(bao, "fixture", {"root": (owner, contender)})

    def test_race_needs_exactly_one_current_owner_and_one_conflict(self):
        for pair in self.pairs.values():
            first, second = pair
            winner, rejected = current(first, "Created"), current(second, "Conflict")
            self.assertEqual(exercise.split_claims(pair, [rejected, winner]), pair)
            self.assertEqual(exercise.split_claims(pair, [current(first, "Conflict"), current(second, "Created")]),
                             pair[::-1])
            with self.assertRaisesRegex(RuntimeError, "two resources acquired"):
                exercise.split_claims(pair, [winner, current(second, "Created")])
            self.assertIsNone(exercise.split_claims(pair, [winner]))
            self.assertIsNone(exercise.split_claims(pair, [current(first, "Conflict"), rejected]))
            rejected["metadata"]["generation"] += 1
            self.assertIsNone(exercise.split_claims(pair, [winner, rejected]))

    def test_concurrent_claim_deletes_loser_before_winner(self):
        pair = self.pairs["root"]
        created = {}

        def create(obj):
            created[obj["metadata"]["name"]] = obj

        def kube(*args):
            if "get" in args:
                first, second = sorted(created)
                return json.dumps({"items": [current(created[first], "Conflict"), current(created[second], "Created")]})
            self.assertIn("patch", args)
            self.assertIn(min(created), args)

        with patch.object(exercise, "create", side_effect=create), patch.object(exercise.lab, "kube", side_effect=kube), \
                patch.object(exercise, "wait") as wait, patch.object(exercise, "check") as check, \
                patch.object(exercise, "delete") as delete:
            exercise.race_claims(Mock(), "fixture", "root", pair)
        self.assertEqual([c.args[0]["metadata"]["name"] for c in delete.call_args_list], sorted(created))
        self.assertEqual([c.args[1] for c in wait.call_args_list], ["Conflict", "Created"])
        self.assertEqual([c.kwargs.get("absent", False) for c in check.call_args_list], [True, False, False, False, True])
        self.assertEqual(len({o["spec"]["name"] for o in created.values()}), 1)
        self.assertEqual(pair[0]["spec"]["deletionPolicy"], "Orphan")

    def test_create_only_preserves_orphan(self):
        owner, contender = self.pairs["root"]
        bao = Mock()
        bao.request.return_value = (200, {"data": owner["spec"]})
        with patch.object(exercise, "create") as create, patch.object(exercise, "delete") as delete, \
                patch.object(exercise, "wait") as wait:
            exercise.refuse_orphan(bao, "fixture", owner, contender)
        strict = create.call_args.args[0]
        self.assertEqual(strict["spec"]["creationPolicy"], "Create")
        self.assertEqual(contender["spec"]["creationPolicy"], "CreateOrAdopt")
        wait.assert_called_once_with(strict, "Conflict")
        delete.assert_called_once_with(strict)
        self.assertEqual(bao.request.call_count, 2)

    @patch.object(exercise, "repair_under_contention")
    def test_handoff_cannot_replace_waiting_contender(self, _repair):
        def observe(obj, state):
            result = current(obj, state)
            result["metadata"]["uid"] = state
            return result
        with patch.object(exercise.lab, "kube"), patch.object(exercise.lab, "wait_ready"), \
                patch.object(exercise, "check"), patch.object(exercise, "wait", side_effect=observe):
            with self.assertRaisesRegex(RuntimeError, "replaced"):
                exercise.exercise(Mock(), "fixture")
