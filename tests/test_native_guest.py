import asyncio
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest

from sims3coop.native import NativeHost, NativeRPC
from sims3coop.presentation import NativeGuest
from sims3coop.protocol import ProtocolError

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"


@unittest.skipUnless(os.name == "nt" and CSC.exists() and shutil.which("dotnet"), "Windows/.NET required")
class NativeGuestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        subprocess.run(["dotnet", "build", str(ROOT / "tools/EnginePatcher/EnginePatcher.csproj"), "-c", "Release", "--nologo"], check=True, capture_output=True)
        patcher = ROOT / "tools/EnginePatcher/bin/Release/net6.0/EnginePatcher.dll"
        def compile_to(target, extra=()):
            result = subprocess.run([str(CSC), "/nologo", "/platform:x86", "/target:exe", "/out:" + str(target),
                *map(str, sorted((ROOT / "mod").glob("*.cs"))), str(ROOT / "tests/fixtures/EngineContract.cs"), *map(str, extra)], capture_output=True, text=True)
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
        first = cls.root / "first.exe"
        compile_to(first)
        generated = []
        for interface, wrapper in (("Sims3.SimIFace.ISacsProxy", "SacsProxy"), ("Sims3.SimIFace.IAnimation", "AnimationProxy")):
            path = cls.root / (wrapper + ".cs")
            subprocess.run(["dotnet", str(patcher), "proxy", str(first), interface, wrapper, str(path)], check=True, capture_output=True)
            generated.append(path)
        original = cls.root / "original.exe"
        compile_to(original, generated)
        cls.exe = cls.root / "TS3W.exe"
        subprocess.run(["dotnet", str(patcher), "patch", str(original), str(cls.exe)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        from sims3coop.windows import GameMemory
        self.processes, self.memories, self.threads, self.logs = [], [], [], []
        self.addCleanup(self.cleanup)
        for args in ([], ["two"]):
            process = subprocess.Popen([str(self.exe), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self.processes.append(process)
            logs = queue.Queue()
            self.logs.append(logs)
            def watch(proc=process, output=logs):
                for line in proc.stdout:
                    output.put(line.strip())
            thread = threading.Thread(target=watch, daemon=True)
            thread.start(); self.threads.append(thread)
            logs.get(timeout=10)
            memory = GameMemory(process.pid)
            memory.locate(); self.memories.append(memory)
            self.assertFalse(memory.supports_bulk)
            memory.allow_blocks = self._testMethodName in ("test_blocks_city", "test_blocks_large_tcp")
            memory.prefer_pages = memory.allow_blocks or self._testMethodName == "test_paged_pair_without_large_buffers"
            asyncio.run(NativeRPC(memory).prepare_frames())
            self.assertEqual(memory.supports_bulk, memory.allow_blocks or not memory.prefer_pages)

    def test_blocks_large_tcp(self):
        for i in range(2):
            self.command(i, "city-burst")
            while self.logs[i].get(timeout=8) != "OBJECTS:done":
                pass
        self.test_intercepted_click_traverses_tcp_and_native_presentation_returns_to_guest()

    def test_autonomous_neighbor_and_vehicle_transform(self):
        async def scenario():
            for i in range(2):
                self.command(i, "neighborhood")
            await asyncio.sleep(0.5)
            host = NativeHost(self.memories[0], self.root / "saves")
            guest = NativeGuest(self.memories[1])
            await host.initialize()
            await guest.apply(await host.capture(), 1)
            self.command(0, "auto-drive")
            await asyncio.sleep(0.5)
            world = await host.capture()
            neighbor = next(s for s in world["sims"] if s["id"] == "3001")
            self.assertTrue(neighbor["queue"][0]["autonomous"])
            self.assertEqual(neighbor["queue"][0]["stage"], "running")
            await guest.apply(world, 2)
            self.command(1, "hud-auto")
            local = await guest.backend.capture()
            mirrored = next(s for s in local["sims"] if s["id"] == "3001")
            self.assertEqual(mirrored["position"], [64, 0, 51])
            self.assertFalse(mirrored["queue"])
            car = next(o for o in local["objects"] if o["class"] == "FixtureVehicle")
            self.assertEqual(car["position"], [64, 0, 50])
            self.assertFalse(await guest.inputs())
            while True:
                line = self.logs[1].get(timeout=5)
                if line.startswith("AUTO:"):
                    self.assertEqual(line, "AUTO:True")
                    break
        asyncio.run(scenario())

    def test_blocks_city(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            guest = NativeGuest(self.memories[1])
            for i, memory in enumerate(self.memories):
                self.assertEqual(len(memory.bulk_bases["export"]), 128)
                self.command(i, "city-burst")
                while self.logs[i].get(timeout=8) != "OBJECTS:done":
                    pass
            await host.initialize()
            for revision in range(1, 4):
                world = await host.capture()
                self.assertEqual(len(world["objects"]), 12128)
                await guest.apply(world, revision)
                self.assertEqual(guest.native_revision, revision)
            self.assertEqual(guest._delta_count, 2)
            local = await guest.backend.capture()
            self.assertEqual({o["id"]: o["identity"] for o in local["objects"]},
                             {o["id"]: o["identity"] for o in world["objects"]})
        asyncio.run(scenario())

    def test_paged_pair_without_large_buffers(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            self.assertIn("binding=pages-v1", await host.initialize())
            self.assertTrue(host.sliced_catalog)
            guest = NativeGuest(self.memories[1])
            for revision in (1, 2):
                world = await host.capture()
                await guest.apply(world, revision)
                self.assertEqual(guest.native_revision, revision)
                self.assertTrue(guest._object_delta)
                for endpoint in (host, guest):
                    self.assertTrue(endpoint.rpc.memory.acknowledged(endpoint.rpc.seq - 2))
                    self.assertFalse(endpoint.rpc.memory.supports_bulk)
        asyncio.run(scenario())

    def cleanup(self):
        for memory in self.memories:
            memory.close()
        for process in self.processes:
            process.terminate(); process.wait(timeout=5)
        for thread in self.threads:
            thread.join(timeout=3)
        for process in self.processes:
            process.stdin.close(); process.stdout.close(); process.stderr.close()

    def command(self, index, line):
        self.processes[index].stdin.write(line + "\n")
        self.processes[index].stdin.flush()

    def details(self, index):
        value = None
        while not self.logs[index].empty():
            line = self.logs[index].get_nowait()
            if line.startswith("DETAIL|"):
                value = line.split("|")
        return value

    def containment(self, index):
        value = None
        while not self.logs[index].empty():
            line = self.logs[index].get_nowait()
            if line.startswith("CONTAIN|"): value = line.split("|")
        return value

    def test_menu_variants_hud_cancel_and_guest_simulation_suppression(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(1, "click-menu")
            await asyncio.sleep(0.35)
            inputs = await guest.inputs()
            self.assertEqual(len(inputs), 1)
            sequence, action = inputs[0]
            self.assertEqual(action["choice"]["path"], ["Books"])
            self.assertEqual(action["choice"]["selected"], ["o:1001"])
            world = await host.capture()
            result = await host.execute({"serial": 501, "epoch": world["epoch"], "household": "202", "action": action})
            self.assertEqual(result["status"], "completed", result)
            await guest.ack_input(sequence)
            self.command(0, "queue-running")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 2)
            self.command(1, "probe"); self.command(0, "probe")
            await asyncio.sleep(0.35)
            guest_probe = host_choice = None
            while not self.logs[1].empty():
                line = self.logs[1].get_nowait()
                if line.startswith("PROBE|"): guest_probe = line.split("|")
            while not self.logs[0].empty():
                line = self.logs[0].get_nowait()
                if line.startswith("CHOICE|"): host_choice = line
            self.assertEqual(guest_probe[1:6], ["0", "0", "1", "True", "1"])
            self.assertNotEqual(guest_probe[6], "none")
            self.assertEqual(host_choice, "CHOICE|2|1001")
            self.command(1, "hud-cancel")
            await asyncio.sleep(0.35)
            cancel = (await guest.inputs())[0]
            self.assertEqual(cancel[1]["kind"], "cancel")
            await host.execute({"serial": 502, "epoch": world["epoch"], "household": "202", "action": cancel[1]})
            await guest.ack_input(cancel[0])
            await guest.apply(await host.capture(), 3)
            self.command(1, "probe")
            await asyncio.sleep(0.35)
            while not self.logs[1].empty():
                line = self.logs[1].get_nowait()
                if line.startswith("PROBE|"): self.assertEqual(line.split("|")[5], "0")
        asyncio.run(scenario())

    def test_shared_inventory_aliases_capture_one_canonical_hidden_owner(self):
        async def scenario():
            self.command(0, "shared-inventory")
            await asyncio.sleep(0.35)
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            world = await host.capture()
            storage = [c for c in world["containers"] if "o:9001" in c["items"]]
            self.assertEqual(storage, [{"owner": "o:9010", "items": ["o:9001"]}])
            self.assertEqual({o["id"] for o in world["objects"]}, {"o:9001", "o:9010", "o:9011", "o:9012"})
            self.assertTrue(next(o for o in world["objects"] if o["id"] == "o:9001")["state"]["inventory"])
        asyncio.run(scenario())

    def test_inventory_transfer_to_other_family_hand_and_world_preserves_identity(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            for revision, command, expected_owner in ((2, "lamp-in-own", "1001"), (3, "lamp-in-remote", "2001")):
                self.command(0, command)
                await asyncio.sleep(0.35)
                world = await host.capture()
                self.assertTrue(world["objects"][0]["state"]["inventory"])
                owner = next(c["owner"] for c in world["containers"] if "o:9001" in c["items"])
                self.assertEqual(owner, expected_owner)
                await guest.apply(world, revision)
                await asyncio.sleep(0.35)
                self.assertEqual(self.containment(1)[1:3], ["True", expected_owner])
            self.command(0, "lamp-hand")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["attachments"][0], {"child": "o:9001", "parent": "1001", "slot": 7, "bone": False})
            await guest.apply(world, 4)
            await asyncio.sleep(0.35)
            self.assertEqual(self.containment(1)[1:], ["False", "0", "1501"])
            self.command(0, "lamp-world")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 5)
            await asyncio.sleep(0.35)
            self.assertEqual(self.containment(1)[1:], ["False", "0", "0"])
        asyncio.run(scenario())

    def test_intercept_object_state_spawn_delete_and_animation_replay(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            world = await host.capture()
            guest = NativeGuest(self.memories[1])
            await guest.apply(world, 1)
            self.assertEqual((await guest.backend.capture())["objects"][0]["identity"], world["objects"][0]["identity"])
            self.command(1, "click-route")
            await asyncio.sleep(0.35)
            intents = await guest.inputs()
            self.assertEqual(len(intents), 1)
            sequence, action = intents[0]
            self.assertEqual(action["actor"], "2001")
            self.assertEqual(action["position"], [4500, 0, 700])
            self.assertTrue(guest.combined_controls)
            self.assertEqual((await guest.controls())[1], intents)
            self.assertEqual(int(self.details(1)[1]), 0, "guest action must never enter its local queue")
            result = await host.execute({"serial": 91, "epoch": world["epoch"], "household": "202", "action": action})
            self.assertEqual(result["status"], "completed")
            await guest.ack_input(sequence)
            self.assertEqual(await guest.inputs(), [])
            self.command(0, "lamp-off")
            self.command(0, "visual")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(len(world["presentation"]), 5)
            self.assertFalse(world["objects"][0]["state"]["IsOn"])
            await guest.apply(world, 2)
            await asyncio.sleep(0.35)
            detail = self.details(1)
            self.assertEqual(detail[3], "False")
            self.assertEqual(detail[4], "1", "native direct animation must replay once")
            self.assertEqual(detail[5], "4", "acquire, actor, parameter and state must reach the native machine")
            await guest.apply(world, 3)
            await asyncio.sleep(0.35)
            self.assertEqual(self.details(1)[4], "1", "a later frame must not repeat old animation commands")
            self.command(0, "lamp-delete")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["objects"], [])
            await guest.apply(world, 4)
            self.command(0, "lamp-new")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["objects"][0]["id"], "o:9999")
            await guest.apply(world, 5)
            self.assertEqual((await guest.backend.capture())["objects"][0]["identity"], world["objects"][0]["identity"])
        asyncio.run(scenario())

    def test_guest_inventory_gates_and_reconnect_reuse_existing_object_aliases(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 100)
            self.command(1, "lamp-in-own")
            await asyncio.sleep(0.35)
            self.assertFalse((await guest.backend.capture())["objects"][0]["state"]["inventory"])
            self.command(0, "lamp-in-remote")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 101)
            self.command(1, "lamp-world")
            self.command(1, "click-route")
            await asyncio.sleep(0.35)
            self.assertTrue((await guest.backend.capture())["objects"][0]["state"]["inventory"])
            # The host changes containment and position while the companion is
            # absent. Rebinding against the new coordinates would now be wrong.
            self.command(0, "lamp-world")
            await asyncio.sleep(0.35)
            world = await host.capture()
            result = await host.execute({"serial": 201, "epoch": world["epoch"], "household": "202",
                "action": {"kind": "move_object", "target": "o:9001", "position": [2700, 0, 500]}})
            self.assertEqual(result["status"], "completed")
            resumed = NativeGuest(self.memories[1])
            await resumed.apply(await host.capture(), 1)
            self.assertEqual(resumed.revision, 1)
            self.assertGreater(resumed.native_revision, 101)
            local = await resumed.backend.capture()
            self.assertEqual(local["objects"][0]["id"], "o:9001")
            self.assertEqual(local["objects"][0]["position"], [2700, 0, 500])
            self.assertFalse(local["objects"][0]["state"]["inventory"])
            pending = await resumed.inputs()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0][1]["actor"], "2001")
            await resumed.ack_input(pending[0][0])
            self.assertEqual(await resumed.inputs(), [])
        asyncio.run(scenario())

    def test_sim_slot_parent_is_applied_and_removed(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(0, "sim-slot")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["attachments"], [{"child": "1001", "parent": "o:9001", "slot": 9, "bone": False}])
            await guest.apply(world, 2)
            self.assertCountEqual((await guest.backend.capture())["attachments"], world["attachments"])
            self.command(0, "sim-unslot")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 3)
            self.assertEqual((await guest.backend.capture())["attachments"], [])
        asyncio.run(scenario())

    def test_expired_prop_and_unknown_driver_recover_without_replaying_twice(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(0, "visual")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 2)
            self.command(0, "visual-expired")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["presentation_base"], 6)
            self.assertEqual(world["presentation"], [])
            self.assertEqual(len(world["presentation_baseline"]), 5)
            await guest.apply(world, 3)
            self.command(0, "visual-unbound")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["presentation_head"], 7)
            await guest.apply(world, 4)
            await guest.apply(world, 5)
            await asyncio.sleep(0.35)
            # One original animation, two stop + restore pairs.
            self.assertEqual(self.details(1)[4], "5")
        asyncio.run(scenario())

    def test_destroyed_animated_object_is_removed_from_presentation_baseline(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(0, "visual-object")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(len(world["presentation_baseline"]), 5)
            await guest.apply(world, 2)
            self.command(0, "lamp-delete")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(world["objects"], [])
            self.assertEqual(world["presentation_baseline"], [])
            await guest.apply(world, 3)
            self.assertEqual((await guest.backend.capture())["objects"], [])
        asyncio.run(scenario())

    def test_multiple_sims_share_nonoccupying_slot_and_occupancy_changes(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(0, "sims-shared-slot")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(len(world["attachments"]), 2)
            self.assertTrue(all(a.get("occupy") is False for a in world["attachments"]))
            await guest.apply(world, 2)
            self.assertCountEqual((await guest.backend.capture())["attachments"], world["attachments"])
            self.command(0, "sim-slot")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(sum(a.get("occupy", True) for a in world["attachments"]), 1)
            await guest.apply(world, 3)
            self.assertCountEqual((await guest.backend.capture())["attachments"], world["attachments"])
            self.command(0, "sims-unslot")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 4)
            self.assertEqual((await guest.backend.capture())["attachments"], [])
        asyncio.run(scenario())

    def test_long_idle_control_traffic_does_not_exhaust_gameplay_outcome_cache(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            self.command(0, "idle-burst")
            def wait_idle():
                import time
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    line = self.logs[0].get(timeout=max(0.1, deadline-time.monotonic()))
                    if line.startswith("IDLE:done:"): return line
                raise AssertionError("idle traffic burst did not finish")
            self.assertEqual(await asyncio.to_thread(wait_idle), "IDLE:done:0")
            world = await host.capture()
            action = {"kind": "go_here", "actor": "2001", "position": [4000, 0, 600]}
            command = {"serial": 301, "epoch": world["epoch"], "household": "202", "action": action}
            self.assertEqual((await host.execute(command))["status"], "completed")
            await host.execute(command)
            self.assertEqual(len(next(s["queue"] for s in (await host.capture())["sims"] if s["id"] == "2001")), 1)
        asyncio.run(scenario())

    def test_bulk_binding_rejects_duplicate_then_swaps_aliases_atomically(self):
        async def scenario():
            guest = NativeGuest(self.memories[1])
            self.command(1, "object-burst")
            await asyncio.sleep(0.35)
            catalog = (await guest.backend.capture())["objects"]
            original = {o["id"]: o["identity"] for o in catalog}
            a, b = list(original)[:2]
            async def bind(table):
                seq = guest.rpc.memory.write_bulk(guest.rpc.epoch, table)
                return await guest.rpc.call("mirror_bind_bulk", [seq, 2])
            with self.assertRaisesRegex(ProtocolError, "Duplicate"):
                await bind(f"{a}\t{b}\n{b}\t{b}\n")
            self.assertEqual(await bind(f"{a}\t{b}\n{b}\t{a}\n"), "2")
            original[a], original[b] = original[b], original[a]
            self.assertEqual({o["id"]: o["identity"] for o in (await guest.backend.capture())["objects"]}, original)
        asyncio.run(scenario())

    def test_new_and_existing_hand_grip_then_release(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            await guest.apply(await host.capture(), 1)
            self.command(0, "grip")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertTrue(world["attachments"][0]["bone"])
            for revision in (2, 3):
                await guest.apply(world, revision)
                self.assertEqual((await guest.backend.capture())["attachments"], world["attachments"])
            self.command(0, "release-grip")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 4)
            self.assertEqual((await guest.backend.capture())["attachments"], [])
        asyncio.run(scenario())

    def test_large_native_frame_uses_one_capture_and_one_apply_rpc(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            guest = NativeGuest(self.memories[1])
            operations = []
            original_host, original_guest = host.rpc.call, guest.rpc.call
            async def capture_call(op, *args, **kwargs):
                operations.append(("host", op))
                return await original_host(op, *args, **kwargs)
            async def apply_call(op, *args, **kwargs):
                operations.append(("guest", op))
                return await original_guest(op, *args, **kwargs)
            host.rpc.call, guest.rpc.call = capture_call, apply_call
            await guest.apply(await host.capture(), 1)
            self.assertEqual([op for side, op in operations if "bind" in op], ["mirror_bind_bulk"])
            operations.clear()
            self.command(0, "object-burst")
            await asyncio.sleep(0.35)
            world = await host.capture()
            self.assertEqual(len(world["objects"]), 2001)
            await guest.apply(world, 2)
            self.assertEqual(operations, [("host", "catalog_sliced"), ("guest", "mirror_bulk")])
            local = await guest.backend.capture()
            self.assertEqual(len(local["objects"]), 2001)
            self.assertEqual({o["id"] for o in local["objects"]}, {o["id"] for o in world["objects"]})
            operations.clear()
            world["objects"][4]["position"] = [900, 0, 100]
            await guest.apply(world, 3)
            self.assertEqual(operations, [("guest", "mirror_delta")])
            local = await guest.backend.capture()
            self.assertEqual(len(local["objects"]), 2001)
            self.assertEqual({o["id"]: o["position"] for o in local["objects"]},
                             {o["id"]: o["position"] for o in world["objects"]})
            with self.assertRaisesRegex(ProtocolError, "Stale object delta"):
                await guest.rpc.call("mirror_delta", [world["epoch"], 4, 0, 1, 2001])
            self.assertEqual((await guest.rpc.call("mirror_status")).split("\t")[1], "3")
        asyncio.run(scenario())

    def test_paged_ipc_remains_compatible_when_bulk_arrays_are_unavailable(self):
        class PagedMemory:
            supports_bulk = False
            def __init__(self, memory): self.memory = memory
            def read(self, offset, length): return self.memory.read(offset, length)
            def write(self, offset, data): return self.memory.write(offset, data)
        async def scenario():
            host = NativeHost(PagedMemory(self.memories[0]), self.root / "saves")
            await host.initialize()
            guest = NativeGuest(PagedMemory(self.memories[1]))
            await guest.apply(await host.capture(), 1)
            self.command(0, "lamp-in-remote")
            self.command(0, "visual")
            await asyncio.sleep(0.35)
            await guest.apply(await host.capture(), 2)
            local = await guest.backend.capture()
            self.assertTrue(local["objects"][0]["state"]["inventory"])
            self.assertEqual(next(c["items"] for c in local["containers"] if c["owner"] == "2001"), ["o:9001"])
            await asyncio.sleep(0.35)
            self.assertEqual(self.details(1)[4:6], ["1", "4"])
        asyncio.run(scenario())

    def test_late_join_adopts_observed_machines_and_recovers_after_history_wrap(self):
        async def scenario():
            # The proxy is installed before the fixture world loads, while no host
            # role has been selected. These calls must survive into a late join.
            self.command(0, "visual")
            await asyncio.sleep(0.35)
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            world = await host.capture()
            self.assertEqual(world["presentation"], [])
            self.assertEqual(len(world["presentation_baseline"]), 5)
            guest = NativeGuest(self.memories[1])
            await guest.apply(world, 1)
            await asyncio.sleep(0.35)
            self.assertEqual(self.details(1)[4:6], ["1", "4"])
            self.command(0, "visual-burst")
            def wait_burst():
                import time
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    line = self.logs[0].get(timeout=max(0.1, deadline-time.monotonic()))
                    if line == "BURST:done": return
                raise AssertionError("presentation burst did not finish")
            await asyncio.to_thread(wait_burst)
            world = await host.capture()
            self.assertGreater(world["presentation_head"], 8192)
            self.assertGreater(world["presentation_base"], 0)
            self.assertLessEqual(len(world["presentation"]), 2048)
            self.assertEqual(len(world["presentation_baseline"]), 5)
            await guest.apply(world, 2)
            await asyncio.sleep(0.35)
            # One old play, one reset stop, one current baseline play. The 3000
            # completed intervening clips must never be replayed as catch-up.
            self.assertEqual(self.details(1)[4], "3")
            await guest.apply(world, 3)
            await asyncio.sleep(0.35)
            self.assertEqual(self.details(1)[4], "3")
        asyncio.run(scenario())

    def test_shared_sim_host_and_guest_clicks_enter_one_native_queue(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            self.command(1, "select-remote")
            await asyncio.sleep(0.55)
            guest = NativeGuest(self.memories[1])
            self.assertEqual(guest.rpc.household, host.rpc.household)
            await guest.apply(await host.capture(), 1)
            self.command(0, "click-route")
            self.command(1, "click-active")
            await asyncio.sleep(0.55)
            (seq, action), = await guest.inputs()
            self.assertEqual(action["actor"], "1001")
            def ids(world):
                return [q["id"] for q in next(s["queue"] for s in world["sims"] if s["id"] == "1001")]
            first = ids(await host.capture())
            self.assertEqual(len(first), 1)
            command = {"epoch": host.world["epoch"], "serial": 12, "household": "101", "action": action}
            result = await host.execute(command)
            self.assertEqual(await host.execute(command), result)
            await guest.ack_input(seq)
            world = await host.capture()
            self.assertEqual(ids(world), first + [result["result"]["interaction"]])
            self.command(0, "click-menu")
            await asyncio.sleep(0.55)
            world = await host.capture()
            ordered = ids(world)
            self.assertEqual(len(ordered), 3)
            self.assertEqual(ordered[:2], first + [result["result"]["interaction"]])
            rows = (await host.rpc.call("describe_queue", ["101", "1001"])).splitlines()
            self.assertEqual([row.split()[0] for row in rows], ordered)
            self.assertIn("UserDirected 0 flags=40", rows[0])
            self.assertIn("UserDirected 0 flags=40", rows[1])
            await guest.apply(world, 2)
            self.command(1, "hud-cancel")
            await asyncio.sleep(0.5)
            (_, cancel), = await guest.inputs()
            self.assertEqual(cancel["interaction"], first[0])
            await host.execute({**command, "serial": 13, "action": cancel})
            self.assertEqual(ids(await host.capture()), ordered[1:])
            await host.rpc.call("role", ["off"])
            self.command(0, "click-route")
            self.command(0, "click-route")
            await asyncio.sleep(0.55)
            stock = ids(await host.capture())
            self.assertEqual(stock[:2], ordered[1:])
            self.assertEqual(len(stock), 3, "stock routes should coalesce again after disconnect")
        asyncio.run(scenario())

    def test_intercepted_click_traverses_tcp_and_native_presentation_returns_to_guest(self):
        from sims3coop.authoritative_client import AuthoritativeClient, run_host, run_native_guest
        from sims3coop.authoritative_net import AuthoritativeServer
        from sims3coop.session_v2 import create_session
        async def scenario():
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                manifest = {"protocol": 2, "game_version": "1.67.2.024037", "save_sha256": "0" * 64, "content_sha256": "1" * 64}
                config, host_invite, guest_invite = create_session(manifest, root / "keys")
                server = AuthoritativeServer(config, root / "server")
                listener = await asyncio.start_server(server.handle, "127.0.0.1", 0, limit=65536)
                port = listener.sockets[0].getsockname()[1]
                host = NativeHost(self.memories[0], root / "saves")
                await host.initialize()
                host_client = await AuthoritativeClient.open("127.0.0.1", port, host_invite, "101")
                guest_client = await AuthoritativeClient.open("127.0.0.1", port, guest_invite, "202")
                mirror = NativeGuest(self.memories[1])
                tasks = [asyncio.create_task(run_host(host_client, host, root / "archives")),
                         asyncio.create_task(run_native_guest(guest_client, mirror))]
                try:
                    await guest_client.wait_world(lambda v: v["status"] == "ready", timeout=12)
                    self.command(0, "speed-normal"); self.command(1, "speed-normal")
                    await guest_client.wait_world(lambda v: v["world"]["clock"]["speed"] == 1, timeout=12)
                    self.command(1, "click-route")
                    def queued(view):
                        for task in tasks:
                            if task.done(): task.result()
                        return any(s["id"] == "2001" and len(s["queue"]) == 1 for s in view["world"]["sims"])
                    await guest_client.wait_world(queued, timeout=15)
                    self.assertEqual(self.details(1)[1], "0")
                    self.command(0, "visual"); self.command(0, "lamp-off")
                    view = await guest_client.wait_world(lambda v: len(v["world"]["presentation"]) == 5, timeout=12)
                    target = view["revision"]
                    for _ in range(40):
                        for task in tasks:
                            if task.done(): task.result()
                        if mirror.revision >= target: break
                        await asyncio.sleep(0.1)
                    self.assertGreaterEqual(mirror.revision, target)
                    detail = self.details(1)
                    self.assertEqual(detail[3:5], ["False", "1"])
                finally:
                    for task in tasks: task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await host_client.close(); await guest_client.close()
                    listener.close(); await listener.wait_closed(); await server.close()
        asyncio.run(scenario())
