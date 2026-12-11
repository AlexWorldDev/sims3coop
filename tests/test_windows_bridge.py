"""Exercise the actual C# mod source through Win32 IPC in a synthetic process.

This verifies our bridge and apply guards, not compatibility with The Sims 3.
"""
import asyncio
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import unittest

from sims3coop.mailbox import INBOUND, OUTBOUND, parse_state, read_slot, write_slot
from test_network import invitation

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"


@unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows .NET Framework compiler required")
class WindowsBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.temp.name) / "TS3W.exe"
        result = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:x86", "/optimize+",
                                 "/out:" + str(cls.exe), *[str(p) for p in sorted((ROOT / "mod").glob("*.cs"))],
                                 str(ROOT / "tests/fixtures/EngineContract.cs")], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError("C# fixture compile failed: " + result.stdout + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        from sims3coop.windows import GameMemory
        self.proc = subprocess.Popen([str(self.exe)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.reports = queue.Queue()
        def watch():
            for line in self.proc.stdout:
                self.reports.put(line.strip())
        self.thread = threading.Thread(target=watch, daemon=True)
        self.thread.start()
        self.reports.get(timeout=10)
        self.memory = GameMemory(self.proc.pid)
        self.memory.locate()
        item = read_slot(self.memory, OUTBOUND)
        self.state = parse_state(item[1])
        self.seq = 2

    def tearDown(self):
        if hasattr(self, "memory"):
            self.memory.close()
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.thread.join(timeout=3)
        self.proc.stdout.close()
        self.proc.stderr.close()

    def send(self, command):
        write_slot(self.memory, INBOUND, self.seq, command)
        self.seq += 2

    def wait_report(self, predicate, timeout=6):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            report = self.reports.get(timeout=max(0.01, end - time.monotonic()))
            if predicate(report):
                return report
        self.fail("No matching C# report")

    def test_real_csharp_capture_apply_and_timeout_restores_autonomy(self):
        self.assertEqual(self.state["household"], "101")
        self.assertEqual(self.state["sims"][0]["id"], "1001")
        self.send(f"APPLY|{self.state['epoch']}|101|202|24000|2001,2500,0,500")
        self.wait_report(lambda line: line == "REPORT|2500|24000|1")
        # No more inbound heartbeat: actual C# watchdog must release the gate.
        self.wait_report(lambda line: line == "REPORT|2500|24000|0")

    def test_cross_household_sim_and_local_overwrite_are_rejected(self):
        epoch = self.state["epoch"]
        self.send(f"APPLY|{epoch}|101|202|99000|1001,9999,0,500")
        self.wait_report(lambda line: line == "REPORT|10|17000|0")
        time.sleep(0.4)
        self.send(f"APPLY|{epoch}|101|101|99000|1001,9999,0,500")
        # Give the mod time to process before observing an unchanged report.
        time.sleep(0.4)
        while not self.reports.empty():
            self.reports.get_nowait()
        self.wait_report(lambda line: line == "REPORT|10|17000|0")

    def test_writes_outside_command_mailbox_are_blocked(self):
        with self.assertRaises(ValueError):
            self.memory.write(0, b"bad")

    def test_native_snapshot_includes_both_families_motives_and_clock(self):
        from sims3coop.native import NativeHost
        async def scenario():
            host = NativeHost(self.memory, Path(self.temp.name) / "saves")
            info = await host.initialize()
            self.assertIn("input_gate=missing", info)
            world = await host.capture()
            self.assertEqual({s["household"] for s in world["sims"]}, {"101", "202"})
            self.assertEqual(world["clock"]["ticks"], 1000)
            self.assertIn("Energy", world["sims"][0]["motives"])
        asyncio.run(scenario())

    def test_native_route_is_queued_once_and_cancellation_reaches_host_queue(self):
        from sims3coop.native import NativeHost
        async def scenario():
            host = NativeHost(self.memory, Path(self.temp.name) / "saves")
            await host.initialize()
            world = await host.capture()
            command = {"serial": 17, "epoch": world["epoch"], "action": {"kind": "go_here", "actor": "2001", "position": [5000, 0, 1000]}}
            first = await host.execute(command)
            repeat = await host.execute(command)
            self.assertEqual(first, repeat)
            world = await host.capture()
            queue = next(s["queue"] for s in world["sims"] if s["id"] == "2001")
            self.assertEqual(len(queue), 1)
            await host.execute({"serial": 18, "epoch": world["epoch"], "action": {"kind": "cancel", "actor": "2001", "interaction": queue[0]["id"]}})
            world = await host.capture()
            self.assertEqual(next(s["queue"] for s in world["sims"] if s["id"] == "2001"), [])
        asyncio.run(scenario())

    def test_stale_world_epoch_cannot_apply(self):
        self.send("APPLY|1|101|202|99000|2001,9999,0,500")
        time.sleep(0.5)
        while not self.reports.empty():
            self.reports.get_nowait()
        self.wait_report(lambda line: line == "REPORT|10|17000|0")

    def test_two_csharp_processes_through_actual_clients_and_tcp_relay(self):
        from sims3coop.client import run_game
        from sims3coop.server import Server
        from sims3coop.windows import GameMemory
        second = subprocess.Popen([str(self.exe), "two"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        reports = queue.Queue()
        def watch():
            for line in second.stdout:
                reports.put(line.strip())
        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        memory2 = None
        try:
            reports.get(timeout=10)
            memory2 = GameMemory(second.pid)
            memory2.locate()

            async def scenario():
                invite = invitation()
                server = Server(invite)
                listener = await asyncio.start_server(server.handle, "127.0.0.1", 0, limit=65536)
                port = listener.sockets[0].getsockname()[1]
                clients = [asyncio.create_task(run_game("127.0.0.1", port, invite, player,
                            invite["manifest"], memory)) for player, memory in (("one", self.memory), ("two", memory2))]
                try:
                    await asyncio.to_thread(self.wait_report, lambda line: line == "REPORT|2500|17000|1")
                    async def remote_received():
                        for _ in range(24):
                            while not reports.empty():
                                if reports.get_nowait() == "REPORT|10|16000|1":
                                    return
                            for client in clients:
                                if client.done():
                                    client.result()
                            await asyncio.sleep(0.25)
                        self.fail("Second process did not receive the first household")
                    await remote_received()
                    self.assertEqual(set(server.room.leases.values()), {"101", "202"})
                    clients[1].cancel()
                    await asyncio.gather(clients[1], return_exceptions=True)
                    await asyncio.to_thread(self.wait_report, lambda line: line == "REPORT|2500|17000|0")
                finally:
                    for client in clients:
                        client.cancel()
                    await asyncio.gather(*clients, return_exceptions=True)
                    listener.close()
                    await listener.wait_closed()
                    await server.close()
            asyncio.run(scenario())
        finally:
            if memory2:
                memory2.close()
            second.terminate()
            second.wait(timeout=5)
            thread.join(timeout=3)
            second.stdout.close()
            second.stderr.close()
