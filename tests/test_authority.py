import copy
import tempfile
from pathlib import Path
import unittest

from sims3coop.authority import Authority
from sims3coop.journal import Journal
from sims3coop.protocol import ProtocolError
from sims3coop.reference_engine import ReferenceEngine, ReferenceMirror


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.clock = 10
        self.journal = Journal(":memory:")
        self.addCleanup(self.journal.close)
        self.room = Authority(self.journal, now=lambda: self.clock)
        self.engine = ReferenceEngine()
        self.room.attach("one", "101")
        self.room.attach("two", "202")
        self.publish()
        self.ready()

    def publish(self):
        self.engine.step()
        self.room.publish("one", self.engine.capture(), self.engine.capabilities)

    def ready(self):
        for player in self.room.peers:
            self.room.acknowledge(player, self.engine.world["epoch"], self.room.revision)

    def submit(self, request="r1", **action):
        return self.room.submit("two", request, self.engine.world["epoch"], action or
            {"kind": "interact", "actor": "2001", "target": "obj:coffee", "definition": "Synthetic.DrinkCoffee"})

    def test_guest_cannot_publish_facts(self):
        with self.assertRaisesRegex(ProtocolError, "only"):
            self.room.publish("two", self.engine.capture(), self.engine.capabilities)

    def test_guest_controls_own_family_on_a_distant_lot(self):
        command = self.submit()
        dispatch = self.room.dispatch()[0]
        self.assertEqual(dispatch["serial"], command["serial"])
        outcome = self.engine.execute(dispatch)
        self.room.outcome("one", dispatch["serial"], dispatch["epoch"], **outcome)
        self.engine.speed(1)
        self.publish()
        mirror = ReferenceMirror()
        mirror.apply(self.room.world, self.room.revision)
        self.assertTrue(mirror.world["objects"][0]["state"]["dirty"])
        self.assertEqual(mirror.world["households"][1]["funds"], 16995)
        self.assertEqual(mirror.world["sims"][1]["motives"]["Energy"], 35)
        self.assertEqual(mirror.world["sims"][1]["queue"][0]["stage"], "completed")

    def test_cannot_control_other_family(self):
        with self.assertRaisesRegex(ProtocolError, "not owned"):
            self.submit(kind="go_here", actor="1001", position=[1, 0, 2])

    def test_duplicate_delivery_cannot_execute_an_action_twice(self):
        self.submit()
        first = self.room.dispatch()[0]
        lost = self.engine.execute(first)
        repeated = self.room.dispatch()[0]
        self.assertEqual(self.engine.execute(repeated), lost)
        self.assertEqual(self.engine.executions, 1)
        self.room.outcome("one", first["serial"], first["epoch"], **lost)
        self.assertFalse(self.room.dispatch())
        self.assertEqual(self.submit()["status"], "completed")

    def test_reusing_request_with_different_action_rejected(self):
        self.submit()
        with self.assertRaisesRegex(ProtocolError, "reused"):
            self.submit(kind="go_here", actor="2001", position=[1, 0, 2])

    def test_only_host_can_resolve_commands(self):
        command = self.submit()
        self.room.dispatch()
        with self.assertRaises(ProtocolError):
            self.room.outcome("two", command["serial"], command["epoch"], "completed", {})

    def test_stale_host_or_unready_mirror_blocks_intents_and_pauses(self):
        self.clock += 6
        with self.assertRaisesRegex(ProtocolError, "waiting"):
            self.submit()
        self.assertEqual(self.room.effective_speed(), 0)
        self.assertEqual(self.room.dispatch(), [])

    def test_both_choose_speed_and_either_can_pause(self):
        self.room.vote_speed("one", 3)
        self.room.vote_speed("two", 1)
        self.assertEqual(self.room.effective_speed(), 1)
        self.room.vote_speed("two", 0)
        self.assertEqual(self.room.effective_speed(), 0)

    def test_disconnect_pauses_and_reconnect_requires_fresh_ack(self):
        self.room.vote_speed("one", 1)
        self.room.vote_speed("two", 1)
        self.room.detach("two")
        self.assertEqual(self.room.effective_speed(), 0)
        self.room.attach("two", "202")
        with self.assertRaises(ProtocolError):
            self.submit()
        self.ready()
        self.submit()

    def test_world_reload_marks_unresolved_commands_uncertain(self):
        command = self.submit()
        self.room.dispatch()
        self.engine = ReferenceEngine("reloaded-world")
        self.publish()
        self.assertEqual(self.journal.get(command["serial"])["status"], "uncertain")
        self.assertFalse(self.room.dispatch())

    def test_save_barrier_drains_pauses_waits_for_mirror_and_requires_archive(self):
        self.submit()
        self.room.request_checkpoint("two", "save-1")
        self.assertEqual(self.room.checkpoint["stage"], "draining")
        with self.assertRaisesRegex(ProtocolError, "barrier"):
            self.submit("r2")
        command = self.room.dispatch()[0]
        self.room.outcome("one", command["serial"], command["epoch"], **self.engine.execute(command))
        self.assertEqual(self.room.checkpoint["stage"], "pausing")
        self.engine.speed(1)
        self.publish()
        self.assertEqual(self.room.checkpoint["stage"], "pausing")
        self.engine.speed(0)
        self.publish()
        self.assertEqual(self.room.checkpoint["stage"], "mirroring")
        self.ready()
        self.assertEqual(self.room.checkpoint["stage"], "saving")
        self.room.saved("one", "save-1", self.engine.world["epoch"])
        self.assertEqual(self.room.checkpoint["stage"], "uploading")
        self.room.checkpoint_committed("save-1", "a" * 64)
        self.assertEqual(self.room.checkpoint["stage"], "complete")
        self.assertEqual(self.room.effective_speed(), 0)

    def test_save_failure_never_announces_success(self):
        self.room.request_checkpoint("one", "save-1")
        self.publish(); self.ready()
        self.room.saved("one", "save-1", self.engine.world["epoch"], error="native save failed: 12")
        self.assertEqual(self.room.checkpoint["stage"], "failed")

    def test_object_deletion_and_movement_are_authoritative(self):
        self.submit(kind="move_object", target="obj:coffee", position=[3000, 0, 20])
        command = self.room.dispatch()[0]
        self.room.outcome("one", command["serial"], command["epoch"], **self.engine.execute(command))
        self.publish()
        self.assertEqual(self.room.world["objects"][0]["position"], [3000, 0, 20])
        with self.assertRaisesRegex(ProtocolError, "home lot"):
            self.submit("r2", kind="delete_object", target="obj:chair")

    def test_capability_gate_rejects_unimplemented_game_features(self):
        self.room.capabilities.remove("interact")
        with self.assertRaisesRegex(ProtocolError, "does not support"):
            self.submit()

    def test_snapshot_validation_is_atomic(self):
        original = copy.deepcopy(self.room.world)
        invalid = self.engine.capture()
        invalid["tick"] += 1
        invalid["objects"][0]["position"] = [float("nan"), 0, 0]
        with self.assertRaises(ProtocolError):
            self.room.publish("one", invalid, self.engine.capabilities)
        self.assertEqual(original, self.room.world)

    def test_frozen_mirror_pauses_even_if_host_continues_to_publish(self):
        self.room.vote_speed("one", 1)
        self.room.vote_speed("two", 1)
        self.clock += 6
        self.publish()
        self.room.acknowledge("one", self.engine.world["epoch"], self.room.revision)
        self.assertEqual(self.room.effective_speed(), 0)
        with self.assertRaisesRegex(ProtocolError, "waiting"):
            self.submit()

    def test_checkpoint_timeout_remains_paused(self):
        self.room.request_checkpoint("one", "timeout-save")
        self.clock += 601
        self.room.advance_checkpoint()
        self.assertEqual(self.room.checkpoint["stage"], "failed")
        self.assertEqual(self.room.effective_speed(), 0)


class JournalRecoveryTests(unittest.TestCase):
    def test_restart_preserves_outcome_reservations_and_rejects_other_session(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite3"
            journal = Journal(path)
            journal.bind("session-1", "fp")
            journal.reserve_household("two", "202")
            command = journal.accept("two", "req1", "epoch-1", {"kind": "go_here"})
            journal.dispatch(command["serial"])
            journal.finish(command["serial"], "epoch-1", "completed", {"interaction": "test"})
            journal.close()
            reopened = Journal(path)
            try:
                reopened.bind("session-1", "fp")
                self.assertEqual(reopened.get(command["serial"])["status"], "completed")
                with self.assertRaises(ProtocolError):
                    reopened.reserve_household("one", "202")
                with self.assertRaises(ProtocolError):
                    reopened.bind("session-2", "fp")
            finally:
                reopened.close()
