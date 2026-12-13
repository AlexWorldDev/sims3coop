import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sims3coop.cli import controlled_connection, inventory, main, parser, verify_player
from sims3coop.kit import ENGINE, PATCHER, SCRIPT, digest, install_kit
from sims3coop.launcher import Launcher, select_pid


class PlayerSetupTests(unittest.TestCase):
    def test_denied_game_process_has_specific_recovery_advice(self):
        from sims3coop.windows import game_access_error
        denied = PermissionError("access denied")
        denied.winerror = 5
        message = str(game_access_error(123, denied))
        for word in ("PID 123", "WinError 5", "без прав администратора", "TS3W.exe"):
            self.assertIn(word, message)
        other = OSError("process exited")
        self.assertIs(game_access_error(123, other), other)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_preflight_separate_paths_wrong_role_changed_save_and_content(self):
        for pc in ("host", "guest"):
            directory = self.root / pc
            save = directory / "Пример.sims3"
            save.mkdir(parents=True)
            (save / "Meta.data").write_bytes(b"fixture")
            (save / "town.nhd").write_bytes(b"world")
            (directory / "mod.package").write_bytes(b"version-one")
            (directory / "inventory.json").write_text(json.dumps(inventory([directory])))
        host, guest, room = (self.root / name for name in ("host", "guest", "room"))
        def inputs(pc):
            return ["--inventory", str(pc / "inventory.json"), "--save", str(pc / "Пример.sims3")]
        self.assertEqual(main(["create-authority", *inputs(host), "--allow-shared", "--out", str(room)]), 0)
        args = parser().parse_args(["check-room", *inputs(guest), "--player", "two", "--invite", str(room / "guest.json")])
        self.assertEqual(verify_player(args)["player"], "two")
        self.assertNotIn(str(host), json.loads((room / "guest.json").read_text()).values())
        args.player = "one"
        with self.assertRaisesRegex(ValueError, "guest.json"):
            verify_player(args)
        args.player = "two"
        (guest / "mod.package").write_bytes(b"version-two")
        (guest / "inventory.json").write_text(json.dumps(inventory([guest])))
        with self.assertRaisesRegex(ValueError, "№1"):
            verify_player(args)
        (guest / "Пример.sims3/town.nhd").write_bytes(b"different-world")
        with self.assertRaisesRegex(ValueError, "Сохранение"):
            verify_player(args)

    def test_kit_mismatch_never_reaches_mods(self):
        kit = self.root / "kit"
        kit.mkdir()
        for name in (*PATCHER, SCRIPT):
            (kit / name).write_bytes(b"fixture")
        hashes = {name: digest(kit / name) for name in (*PATCHER, SCRIPT)}
        hashes[ENGINE] = "0" * 64
        (kit / "hashes.json").write_text(json.dumps(hashes))
        mods = self.root / "Mods"
        with patch("sims3coop.kit.shutil.which", return_value="dotnet"), patch(
                "sims3coop.kit.extract_references"), patch("sims3coop.kit.make_override", return_value=kit / SCRIPT):
            with self.assertRaisesRegex(ValueError, "библиотеки"):
                install_kit(self.root, mods, kit)
        self.assertFalse(mods.exists())

    def test_incomplete_save_cannot_issue_invites(self):
        save = self.root / "Broken.sims3"
        save.mkdir()
        (save / "Meta.data").write_bytes(b"fixture")
        (save / "town.nhd").touch()
        (self.root / "mod.package").write_bytes(b"content")
        data = self.root / "inventory.json"
        data.write_text(json.dumps(inventory([self.root])))
        room = self.root / "room"
        self.assertEqual(main(["create-authority", "--save", str(save), "--inventory", str(data),
                               "--out", str(room)]), 1)
        self.assertFalse(room.exists())

    def test_close_waits_for_install_and_blocks_simultaneous_inventory(self):
        from unittest.mock import Mock
        ui = Launcher.__new__(Launcher)
        ui.quick = Mock(active=False, thread=None)
        ui.root, ui.status = Mock(), Mock()
        process = Mock(stdin=None)
        process.poll.return_value = None
        ui.jobs = {"установка": process}
        with self.assertRaisesRegex(ValueError, "установкой"):
            ui.start("опись", ["inventory"])
        ui.close()
        ui.quick.stop.set.assert_called_once()
        process.terminate.assert_not_called()
        ui.root.destroy.assert_not_called()
        process.poll.return_value = 0
        ui.root.after.call_args.args[1]()
        ui.root.destroy.assert_called_once()

    def test_select_process_only_when_unambiguous(self):
        one = '"Ts3W.exe","123","Console"'
        self.assertEqual(select_pid(one), 123)
        for listing in ('"Other.exe","7"', one + '\n"TS3.exe","456"'):
            with self.assertRaises(ValueError):
                select_pid(listing)

    def test_launcher_stop_runs_cleanup(self):
        import threading
        stop = threading.Event()
        cleaned = []
        class Pipe:
            def read(self, size):
                stop.wait(3)
                return b""
        async def connection():
            try:
                stop.set()
                await asyncio.sleep(10)
            finally:
                cleaned.append(True)
        asyncio.run(controlled_connection(connection, Pipe()))
        self.assertEqual(cleaned, [True])

    def test_launcher_button_uses_the_text_pipe_of_the_connected_player(self):
        import io
        from unittest.mock import Mock
        ui = Launcher.__new__(Launcher)
        ui.quick = Mock(active=True, ready=True)
        ui.player = Mock()
        ui.player.get.return_value = ui.connected_role = "one"
        ui.status = Mock()
        process = Mock(stdin=io.StringIO())
        process.poll.return_value = None
        ui.jobs = {"подключение": process}
        ui.checkpoint()
        self.assertEqual(process.stdin.getvalue(), "S")
        ui.stop()
        self.assertFalse(ui.quick.ready)
        ui.quick.stop.set.assert_called_once()
        self.assertTrue(process.stdin.closed)
        process.terminate.assert_not_called()

    def test_launcher_requests_one_save_while_button_is_busy(self):
        import threading
        done = threading.Event()
        saved = []
        class Pipe:
            requests = 0
            def read(self, size):
                self.requests += 1
                if self.requests <= 2:
                    return b"S"
                done.wait(3)
                return b""
        async def save():
            saved.append("requested")
            await asyncio.sleep(0.05)
            done.set()
        asyncio.run(controlled_connection(lambda: asyncio.sleep(5), Pipe(), save))
        self.assertEqual(saved, ["requested"])
