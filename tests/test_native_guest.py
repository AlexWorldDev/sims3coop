import asyncio
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest

from sims3coop.native import NativeHost
from sims3coop.presentation import NativeGuest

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

    def test_intercept_object_state_spawn_delete_and_animation_replay(self):
        async def scenario():
            host = NativeHost(self.memories[0], self.root / "saves")
            await host.initialize()
            world = await host.capture()
            guest = NativeGuest(self.memories[1])
            await guest.apply(world, 1)
            self.command(1, "click-route")
            await asyncio.sleep(0.35)
            intents = await guest.inputs()
            self.assertEqual(len(intents), 1)
            sequence, action = intents[0]
            self.assertEqual(action["actor"], "2001")
            self.assertEqual(action["position"], [4500, 0, 700])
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
