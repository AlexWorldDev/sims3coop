import asyncio
import base64
import json
from pathlib import Path
import tempfile
import unittest

from sims3coop.authoritative_client import AuthoritativeClient, run_host, run_mirror, run_native_guest
from sims3coop.authoritative_net import AuthoritativeServer
from sims3coop.checkpoints import restore_archive
from sims3coop.protocol import ProtocolError, SessionBusy
from sims3coop.reference_engine import ReferenceEngine, ReferenceMirror
from sims3coop.session_v2 import create_session


class NetworkRoom(unittest.IsolatedAsyncioTestCase):
    shared = False

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        manifest = {"protocol": 2, "game_version": "1.67.2.024037", "save_sha256": "0" * 64, "content_sha256": "1" * 64}
        shared = self.shared
        config, self.host_invite, self.guest_invite = create_session(manifest, self.root / "invites", allow_shared=shared)
        self.server = AuthoritativeServer(config, self.root / "server")
        self.listener = await asyncio.start_server(self.server.handle, "127.0.0.1", 0, limit=65536)
        self.port = self.listener.sockets[0].getsockname()[1]
        self.host = await AuthoritativeClient.open("127.0.0.1", self.port, self.host_invite, "101")
        self.engine = ReferenceEngine(save_root=self.root / "native-saves")
        self.host_task = asyncio.create_task(run_host(self.host, self.engine, self.root / "host-archives"))
        self.guest = await AuthoritativeClient.open("127.0.0.1", self.port, self.guest_invite, "101" if shared else "202")
        self.mirror = ReferenceMirror()
        self.mirror_task = asyncio.create_task(run_mirror(self.guest, self.mirror))
        await self.guest.wait_world(lambda v: v["status"] == "ready", timeout=6)

    async def asyncTearDown(self):
        for task in (self.host_task, self.mirror_task):
            task.cancel()
        await asyncio.gather(self.host_task, self.mirror_task, return_exceptions=True)
        await self.host.close()
        await self.guest.close()
        self.listener.close()
        await self.listener.wait_closed()
        await self.server.close()
        self.temp.cleanup()


class HostIdleTests(unittest.IsolatedAsyncioTestCase):
    def test_wake_coalesces_without_displacing_reliable_replies(self):
        server = AuthoritativeServer.__new__(AuthoritativeServer)
        queue = asyncio.Queue(maxsize=1)
        server.update_queues = {"one": queue}
        server.dirty = set()
        server.wake("two")
        self.assertFalse(server.dirty)
        for _ in range(100):
            server.wake("one")
        self.assertIsNone(queue.get_nowait())
        server.dirty.clear()
        queue.put_nowait({"type": "accepted"})
        server.wake("one")
        self.assertEqual(queue.get_nowait(), {"type": "accepted"})
        self.assertEqual(server.dirty, {"one"})

    async def test_host_frames_delivered_together_remain_connected_and_ordered(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = {"game_version": "1.67.2.024037", "save_sha256": "0"*64, "content_sha256": "1"*64}
            config, one, _ = create_session(manifest, root / "invites")
            server = AuthoritativeServer(config, root / "server")
            listener = await asyncio.start_server(server.handle, "127.0.0.1", 0)
            port = listener.sockets[0].getsockname()[1]
            host = await AuthoritativeClient.open("127.0.0.1", port, one, "101")
            engine = ReferenceEngine()
            try:
                for _ in range(5):
                    engine.step()
                    await host.send({"type": "host_world", "world": engine.capture(),
                                     "capabilities": engine.capabilities})
                current = await host.wait_world(lambda v: v["revision"] == 5, timeout=6)
                self.assertEqual(current["world"]["tick"], 5)
                await host.applied(current)
                await host.wait_world(lambda v: v["status"] == "ready", timeout=5)
            finally:
                await host.close()
                listener.close()
                await server.close()
                await listener.wait_closed()

    async def test_native_host_parks_without_guest_and_sends_fresh_world_on_join(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = {"game_version": "1.67.2.024037", "save_sha256": "0"*64, "content_sha256": "1"*64}
            config, one, two = create_session(manifest, root / "invites")
            server = AuthoritativeServer(config, root / "server")
            listener = await asyncio.start_server(server.handle, "127.0.0.1", 0)
            port = listener.sockets[0].getsockname()[1]
            engine = ReferenceEngine()
            engine.sliced_catalog = True
            host = await AuthoritativeClient.open("127.0.0.1", port, one, "101")
            task = asyncio.create_task(run_host(host, engine, root / "out"))
            guest = None
            try:
                await host.wait_world(lambda v: v.get("host_receipt") and server.authority.parked, timeout=5)
                self.assertEqual(set(host.latest["world"]), {"epoch"})
                revision = server.authority.revision
                await asyncio.sleep(0.8)
                self.assertEqual(server.authority.revision, revision)
                engine.world["households"][0]["funds"] = 12345
                guest = await AuthoritativeClient.open("127.0.0.1", port, two, "202")
                fresh = await guest.wait_world(timeout=5)
                self.assertGreater(fresh["revision"], revision)
                self.assertEqual(fresh["world"]["households"][0]["funds"], 12345)
                await guest.applied(fresh)
                await guest.wait_world(lambda v: v["status"] == "ready", timeout=5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if guest:
                    await guest.close()
                await host.close()
                listener.close()
                await listener.wait_closed()
                await server.close()


class SharedHouseholdTests(NetworkRoom):
    shared = True

    async def test_guest_recovers_committed_copy_once_without_overwriting(self):
        import os
        save = self.engine.save
        extra = os.urandom(320000)
        def bigger_save(request):
            folder = save(request)
            (folder / "Meta.data").write_bytes(extra)
            return folder
        self.engine.save = bigger_save
        folder = self.root / "recovered"
        with self.assertRaisesRegex(ProtocolError, "Нет готового"):
            await self.guest.recover_copy(folder)
        await self.host.checkpoint("player-save", timeout=12)
        await self.guest.wait_world(lambda v: (v["checkpoint"] or {}).get("stage") == "complete")
        restored = await self.guest.recover_copy(folder)
        self.assertEqual(restored.name, "Coop_player-save.sims3")
        self.assertEqual((restored / "Meta.data").read_bytes(), extra)
        with self.assertRaises(FileExistsError):
            await self.guest.recover_copy(folder)
        self.assertEqual(list(folder.iterdir()), [restored])
        self.assertEqual((restored / "Meta.data").read_bytes(), extra)

    async def test_authenticated_probe_does_not_replace_a_player_or_change_speed(self):
        from sims3coop.client import connect
        original = dict(self.server.players)
        await self.host.vote_speed(1)
        await self.guest.vote_speed(1)
        await self.guest.wait_world(lambda v: v["speed"] == 1 and v["players"] == 2)
        invite = self.guest_invite
        result = await connect("127.0.0.1", self.port, invite, "two", None, invite["manifest"], protocol=2, probe=True)
        self.assertEqual(result, {"type": "probe", "allow_shared": True})
        with self.assertRaisesRegex(ProtocolError, "authentication"):
            await connect("127.0.0.1", self.port, invite, "one", None, invite["manifest"], protocol=2, probe=True)
        self.assertEqual(self.server.players, original)
        self.assertEqual(self.server.authority.effective_speed(), 1)

    async def test_slow_save_keeps_both_connections_and_defers_input(self):
        save = self.engine.save
        async def slow_save(request):
            # Longer than both the old 10s mirror wait and 15s TCP timeout.
            await asyncio.sleep(16)
            return save(request)
        self.engine.save = slow_save
        checkpoint = asyncio.create_task(self.guest.checkpoint("slow-save", timeout=30))
        await self.guest.wait_world(lambda v: (v["checkpoint"] or {}).get("stage") == "saving")
        route = {"kind": "go_here", "actor": "1001", "position": [3, 0, 5]}
        click = asyncio.create_task(self.guest.intent(route, timeout=30))
        await asyncio.sleep(1)
        self.assertEqual(self.engine.executions, 0)
        self.assertEqual((await checkpoint)["stage"], "complete")
        self.assertEqual((await click)["status"], "completed")
        self.assertEqual(self.engine.executions, 1)
        self.assertFalse(self.mirror_task.done())

    async def test_retry_after_busy_and_lost_reply_keeps_original_click_order(self):
        self.engine.capabilities = [*self.engine.capabilities, "presentation-sacs-v1"]
        await self.guest.wait_world(lambda v: "presentation-sacs-v1" in v["capabilities"])
        self.mirror_task.cancel()
        await asyncio.gather(self.mirror_task, return_exceptions=True)
        class Inputs:
            epoch = None
            def __init__(self):
                self.rpc = self
                self.done = asyncio.Event()
                self.acked = []
            async def apply(self, world, revision):
                self.epoch = world["epoch"]
            async def call(self, operation, **kwargs):
                return "-1"
            async def inputs(self):
                return [(seq, {"kind":"go_here", "actor":"1001", "position":[seq,0,1]})
                        for seq in (1, 2) if seq not in self.acked]
            async def ack_input(self, seq):
                self.acked.append(seq)
                if len(self.acked) == 2:
                    self.done.set()
        inputs = Inputs()
        attempts = []
        submit = self.server.authority.submit
        def busy_once(player, request, epoch, action):
            attempts.append(request)
            if len(attempts) == 1:
                raise SessionBusy("saving")
            return submit(player, request, epoch, action)
        self.server.authority.submit = busy_once
        intent = self.guest.intent
        async def lose_reply(*args, **kwargs):
            result = await intent(*args, **kwargs)
            if len(attempts) == 2:
                raise TimeoutError("reply lost")
            return result
        self.guest.intent = lose_reply
        self.mirror_task = asyncio.create_task(run_native_guest(self.guest, inputs))
        await asyncio.wait_for(inputs.done.wait(), 10)
        self.assertEqual(inputs.acked, [1, 2])
        self.assertEqual(attempts, ["guest-synthetic-world-1-1"] * 3 + ["guest-synthetic-world-1-2"])
        self.assertEqual(self.engine.executions, 2)

    async def test_same_sim_concurrent_routes_switching_retries_and_cancellation(self):
        sims = self.engine.world["sims"]
        sims.append({**sims[0], "id": "1002", "queue": []})
        await self.guest.wait_world(lambda v: len(v["world"]["sims"]) == 3)
        def route(actor, x):
            return {"kind": "go_here", "actor": actor, "position": [x, 0, 3]}
        results = await asyncio.gather(self.host.intent(route("1001", 1), request="click"),
                                       self.guest.intent(route("1001", 2), request="click"))
        ordered = [c["result"]["interaction"] for c in sorted(results, key=lambda c: c["serial"])]
        self.assertEqual([q["id"] for q in sims[0]["queue"]], ordered)
        retry = await self.guest.intent(route("1001", 2), request="click")
        self.assertEqual(retry["serial"], results[1]["serial"])
        self.assertEqual(self.engine.executions, 2)
        await self.guest.intent({"kind": "cancel", "actor": "1001", "interaction": ordered[0]})
        self.assertEqual([q["id"] for q in sims[0]["queue"]], ordered[1:])
        for player in (self.guest, self.host):
            await player.intent(route("1002", 4))
        self.assertEqual(len(sims[2]["queue"]), 2)
        with self.assertRaisesRegex(ProtocolError, "not owned"):
            await self.guest.intent(route("2001", 5))


class AuthoritativeNetworkTests(NetworkRoom):
    async def test_complete_interaction_object_clock_checkpoint_roundtrip(self):
        await self.host.vote_speed(1)
        await self.guest.vote_speed(1)
        outcome = await self.guest.intent({"kind": "interact", "actor": "2001", "target": "obj:coffee", "definition": "Synthetic.DrinkCoffee"})
        self.assertEqual(outcome["status"], "completed")
        await self.guest.wait_world(lambda v: v["world"]["objects"][0]["state"]["uses"] == 1)
        self.assertEqual(self.engine.executions, 1)
        self.assertEqual(self.guest.latest["world"]["households"][1]["funds"], 16995)
        self.assertGreater(self.guest.latest["world"]["clock"]["ticks"], 1000)
        checkpoint = await self.guest.checkpoint("save-network", timeout=10)
        self.assertEqual(checkpoint["stage"], "complete")
        downloaded = self.root / "download.zip"
        digest = await self.guest.download("save-network", downloaded)
        self.assertEqual(digest, checkpoint["sha256"])
        destination = self.root / "restored.sims3"
        restore_archive(downloaded, destination, digest)
        saved = json.loads((destination / "SYNTHETIC_NOT_A_SIMS_SAVE.nhd").read_text())
        self.assertEqual(saved["objects"][0]["state"]["uses"], 1)
        self.assertEqual(saved["clock"]["speed"], 0)

    async def test_status_updates_reuse_only_the_same_world_revision(self):
        self.host_task.cancel()
        await asyncio.gather(self.host_task, return_exceptions=True)
        first = await self.guest.wait_world(lambda v: v.get("reuse_world"), timeout=4)
        self.assertTrue(first["world"]["objects"])
        await self.guest.vote_speed(1)
        await self.host.vote_speed(1)
        next_view = await self.guest.wait_world(lambda v: v["speed"] == 1, timeout=4)
        self.assertEqual(next_view["revision"], first["revision"])
        self.assertIs(next_view["world"], first["world"])

    async def test_guest_key_cannot_impersonate_host(self):
        forged = {**self.guest_invite, "player": "one"}
        with self.assertRaisesRegex(ProtocolError, "authentication"):
            await AuthoritativeClient.open("127.0.0.1", self.port, forged, "101")

    async def test_wrong_family_command_rejected_without_disconnect(self):
        with self.assertRaisesRegex(ProtocolError, "not owned"):
            await self.guest.intent({"kind": "go_here", "actor": "1001", "position": [0, 0, 0]})
        outcome = await self.guest.intent({"kind": "go_here", "actor": "2001", "position": [5000, 0, 500]})
        self.assertEqual(outcome["status"], "completed")

    async def test_large_world_is_fragmented_and_mirrored_without_truncation(self):
        self.engine.world["objects"] += [{"id": "o:" + str(i), "resource": "SYNTHETIC/object", "lot": "11", "position": [i, 0, 0], "state": {"name": "x" * 80}} for i in range(1200)]
        view = await self.guest.wait_world(lambda v: len(v["world"]["objects"]) == 1202)
        self.assertEqual(len(view["world"]["objects"]), 1202)
        self.assertFalse(self.mirror_task.done())

    async def test_no_checkpoint_capability_rejection_returns_promptly(self):
        self.engine.capabilities = [x for x in self.engine.capabilities if x != "save"]
        await self.guest.wait_world(lambda v: "save" not in v["capabilities"])
        with self.assertRaisesRegex(ProtocolError, "native saving"):
            await self.guest.checkpoint("no-save", timeout=3)

    async def test_result_pagination_and_old_request_replay(self):
        action = {"kind": "go_here", "actor": "2001", "position": [2500, 0, 500]}
        last = 0
        for index in range(140):
            command = self.server.journal.accept("two", "old-" + str(index), self.engine.world["epoch"], action)
            last = command["serial"]
            self.server.journal.dispatch(last)
            self.server.journal.finish(last, command["epoch"], "completed", {"fixture": index})
        await self.guest.wait_world(lambda v: self.guest.result_cursor >= last)
        replay = await self.guest.intent(action, request="old-0")
        self.assertEqual(replay["result"], {"fixture": 0})

    async def test_inventory_slots_survive_tcp_reconnect_and_checkpoint_restore(self):
        action = {"kind": "go_here", "actor": "2001", "position": [4200, 0, 500]}
        outcome = await self.guest.intent(action, request="before-reconnect")
        self.assertEqual(outcome["status"], "completed")
        self.engine.world["objects"][0]["state"]["inventory"] = True
        self.engine.world["containers"] = [{"owner": "2001", "items": ["obj:coffee"]}]
        self.engine.world["attachments"] = [{"child": "obj:chair", "parent": "1001", "slot": 7, "bone": False}]
        await self.guest.wait_world(lambda v: bool(v["world"]["containers"]))
        self.mirror_task.cancel()
        await asyncio.gather(self.mirror_task, return_exceptions=True)
        await self.guest.close()
        for _ in range(50):
            if "two" not in self.server.authority.peers:
                break
            await asyncio.sleep(0.05)
        self.assertNotIn("two", self.server.authority.peers)
        await self.host.wait_world(lambda v: v["speed"] == 0)
        self.guest = await AuthoritativeClient.open("127.0.0.1", self.port, self.guest_invite, "202")
        self.mirror = ReferenceMirror()
        self.mirror_task = asyncio.create_task(run_mirror(self.guest, self.mirror))
        await self.guest.wait_world(lambda v: v["status"] == "ready")
        replay = await self.guest.intent(action, request="before-reconnect")
        self.assertEqual(replay["serial"], outcome["serial"])
        self.assertEqual(self.engine.executions, 1)
        checkpoint = await self.guest.checkpoint("inventory-reconnect", timeout=10)
        path = self.root / "inventory-reconnect.zip"
        digest = await self.guest.download("inventory-reconnect", path)
        self.assertEqual(digest, checkpoint["sha256"])
        restored = self.root / "inventory-restored.sims3"
        restore_archive(path, restored, digest)
        world = json.loads((restored / "SYNTHETIC_NOT_A_SIMS_SAVE.nhd").read_text())
        self.assertEqual(world["containers"], self.engine.world["containers"])
        self.assertEqual(world["attachments"], self.engine.world["attachments"])
        self.assertEqual(world["clock"]["speed"], 0)
