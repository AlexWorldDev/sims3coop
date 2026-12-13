import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from sims3coop.kit import ENGINE, SCRIPT, digest
from sims3coop.launcher import require_closed_game
from sims3coop.recovery import disable_coop, install_probe, profile_for, relocate_city, report, set_windowed
from sims3coop.recovery import LaunchTrace, script_only
from sims3coop.install import PROBE, script_keys
from third_party.sims3_mcp.dbpf import TYPE_XML, Package


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Windows runners may expose TEMP under an 8.3 alias. Compare and
        # inject rename failures on the same canonical paths as profile_for.
        self.root = Path(temp.name).resolve() / "Игра"
        self.saves = self.root / "Saves"
        self.saves.mkdir(parents=True)
        self.packages = self.root / "Mods/Packages"
        self.packages.mkdir(parents=True)
        for name in (SCRIPT, ENGINE, "another.package", "Sims3Coop.other.package"):
            (self.packages / name).write_bytes(name.encode())
        self.cache = self.root / "scriptCache.package"
        self.cache.write_bytes(b"cache")
        self.ini = self.root / "Options.ini"
        self.ini.write_bytes(b"\xef\xbb\xbffullScreen = 1\r\nresolution = 1600 900 60\r\nother = \xff\r\n")

    def test_hide_and_restore_one_selected_shared_city_only(self):
        broken = self.saves / "Coop_fedcba1234.sims3"
        original = self.saves / "Family.sims3"
        for folder in (broken, original):
            folder.mkdir()
            (folder / "city.nhd").write_bytes(b"untouched")
        for candidate in (original, self.saves, self.root / broken.name):
            with self.assertRaises(ValueError):
                relocate_city(self.saves, candidate)
        backup = relocate_city(self.saves, broken)
        self.assertEqual(backup, self.root / "Sims3Coop-Hidden" / broken.name)
        self.assertFalse(broken.exists())
        self.assertTrue(original.is_dir())
        broken.mkdir()
        with self.assertRaises(ValueError):
            relocate_city(self.saves, backup, restore=True)
        broken.rmdir()
        self.assertEqual(relocate_city(self.saves, backup, restore=True), broken)
        self.assertEqual((broken / "city.nhd").read_bytes(), b"untouched")
        self.assertEqual(self.cache.read_bytes(), b"cache")

    def test_only_exact_package_names_and_cache_move_outside_mods(self):
        town = self.saves / "World.sims3"
        town.mkdir()
        (town / "world.nhd").write_bytes(b"snapshot")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        backup = disable_coop(self.saves)
        self.assertEqual(backup.parent, self.root)
        for original, content in before.items():
            if original.name in (SCRIPT, ENGINE, self.cache.name):
                self.assertFalse(original.exists())
                self.assertEqual((backup / original.name).read_bytes(), content)
            else:
                self.assertEqual(original.read_bytes(), content)
        self.cache.write_bytes(b"new")
        with self.assertRaises(ValueError):
            disable_coop(self.saves)
        self.assertEqual(self.cache.read_bytes(), b"new")

    def test_failure_moving_cache_restores_packages(self):
        rename = Path.rename
        def lock(path, target):
            if path == self.cache:
                raise PermissionError("locked")
            return rename(path, target)
        with patch.object(Path, "rename", lock), self.assertRaises(OSError):
            disable_coop(self.saves)
        for name in (SCRIPT, ENGINE):
            self.assertEqual((self.packages / name).read_bytes(), name.encode())
        self.assertEqual(self.cache.read_bytes(), b"cache")

    def test_isolate_engine_with_and_without_existing_packages(self):
        cfg = self.packages.parent / "Resource.cfg"
        cfg.write_text("Priority 500\nPackedFile Packages/*.package\n")
        kit = self.root / "kit"
        kit.mkdir()
        (kit / SCRIPT).write_bytes(b"bundled")
        (kit / "hashes.json").write_text(json.dumps({SCRIPT: digest(kit / SCRIPT)}))
        with patch("sims3coop.recovery.RESOURCES", self.root):
            with self.assertRaises(ValueError):
                script_only(self.saves)
            for name in ("another.package", "Sims3Coop.other.package"):
                (self.packages / name).unlink()
            backup = script_only(self.saves)
            self.assertEqual((backup / ENGINE).read_bytes(), ENGINE.encode())
            self.assertEqual((backup / SCRIPT).read_bytes(), SCRIPT.encode())
            self.assertEqual((backup / self.cache.name).read_bytes(), b"cache")
            self.assertFalse(self.cache.exists())
            self.assertFalse((self.packages / ENGINE).exists())
            disable_coop(self.saves)
            self.cache.write_bytes(b"new")
            script_only(self.saves)
            self.assertEqual((self.packages / SCRIPT).read_bytes(), b"bundled")
            self.assertFalse((self.packages / ENGINE).exists())
            self.assertFalse(self.cache.exists())

    def test_trace_filters_old_crashes_and_records_exit_without_personal_data(self):
        (self.root / "xcpt-PRIVATE.txt").write_text("Free virtual memory: 450 Mb\n")
        trace = LaunchTrace(self.saves)
        trace.exit_code = -1073741819
        text = report(self.saves, trace=trace)
        self.assertIn("0xC0000005", text)
        self.assertNotIn("450 Mb", text)
        self.assertIn("Нового xcpt", text)
        (self.root / "xcpt-PRIVATE.txt").unlink()
        (self.root / "xcpt-NEW-PRIVATE.txt").write_text(
            'Free virtual memory: 463 Mb\naddress: 0x1234 "C:\\PRIVATE\\MSVCR80.dll":0x0001:0x000162d7\n')
        text = report(self.saves, trace=trace)
        for expected in ("463 Mb", "MSVCR80.dll", "0x0001:0x000162d7"):
            self.assertIn(expected, text)
        self.assertNotIn("PRIVATE", text)

    def test_control_package_contains_no_script_and_leaves_existing_cache(self):
        cfg = self.packages.parent / "Resource.cfg"
        cfg.write_text("Priority 500\nPackedFile Packages/*.package\n")
        with self.assertRaises(ValueError):
            install_probe(self.saves)
        for path in self.packages.iterdir():
            path.unlink()
        install_probe(self.saves)
        target = self.packages / PROBE
        package = Package(str(target))
        self.assertFalse(script_keys(target))
        self.assertEqual(len(package.entries), 1)
        self.assertEqual(len(package.find(TYPE_XML)), 1)
        self.assertIn("Контрольный пакет установлен", report(self.saves))
        with self.assertRaises(ValueError):
            install_probe(self.saves)
        backup = disable_coop(self.saves)
        self.assertTrue((backup / PROBE).is_file())
        self.assertFalse(target.exists())
        self.assertEqual(self.cache.read_bytes(), b"cache")

    def test_wrong_profile_and_malformed_settings(self):
        with self.assertRaises(ValueError):
            profile_for(self.root / "Mods")
        with self.assertRaises(ValueError):
            profile_for(self.root / "wrong/Saves")
        for raw in (b"nothing", b"fullscreen=1\nfullscreen = 0", b"fullscreen = 0"):
            self.ini.write_bytes(raw)
            with self.assertRaises(ValueError):
                set_windowed(self.saves)
            self.assertEqual(self.ini.read_bytes(), raw)

    def test_running_game_or_unreadable_list_blocks_recovery(self):
        windows = Mock(name="windows")
        windows.name = "nt"
        windows.environ = {"SystemRoot": "Windows"}
        with patch("sims3coop.launcher.os", windows), patch("sims3coop.launcher.subprocess") as process:
            process.run.return_value.returncode = 0
            for listing in (b"", b'"TS3W.exe","12"', b'"TS3.exe","14"', b'"Sims3LauncherW.exe","15"'):
                process.run.return_value.stdout = listing
                with self.assertRaises(ValueError):
                    require_closed_game()
            process.run.return_value.stdout = b'"Other.exe","16"'
            require_closed_game()

    def test_windowed_changes_only_one_byte_with_full_backup(self):
        raw = self.ini.read_bytes()
        backup = set_windowed(self.saves)
        self.assertEqual((backup / "Options.ini").read_bytes(), raw)
        self.assertEqual(self.ini.read_bytes(), raw.replace(b"= 1\r", b"= 0\r"))
        self.assertTrue((self.packages / ENGINE).is_file())

    def test_report_omits_personal_data_and_paths(self):
        (self.root / "DeviceConfig.log").write_text(
            "User name: PRIVATE\nName (driver): GPU 123\nTexture memory: 32MB <<OVERRIDE>>\n"
            "Name (database): GPU [Found: 0, Matched: 1]\nComputer name: PRIVATE\n")
        (self.root / "xcpt-PRIVATE.txt").write_text(
            'Commandline: C:\\PRIVATE\\TS3W.exe\nFree virtual memory: 50 Mb\n'
            'type: 0xc0000005, ACCESS_VIOLATION\naddress: 0xabcdef "C:\\PRIVATE\\d3d9.dll":0x1234\n')
        (self.root / "xcpt-PRIVATE.mdmp").write_bytes(b"PRIVATE")
        text = report(self.saves)
        for token in ("1600 900 60", "GPU 123", "Found: 0", "50 Mb", "0xc0000005", "d3d9.dll", "32MB"):
            self.assertIn(token, text)
        for private in ("PRIVATE", "another.package", str(self.root)):
            self.assertNotIn(private, text)

    def test_missing_original_script_package_is_distinct_from_user_cache(self):
        game = self.root / "Game/Bin"
        game.mkdir(parents=True)
        (game / "TS3W.exe").touch()
        (game / "simcore.package").write_bytes(b"DBPF")
        (game / "gameplay.package").write_bytes(b"broken")
        text = report(self.saves, game)
        self.assertIn("отсутствует scripts.package", text)
        self.assertIn("Неверный заголовок gameplay.package", text)
        self.assertNotIn("simcore.package", text)
        self.assertIn("scriptCache.package — есть", text)

    def test_compare_pc_fingerprints_and_read_named_exception(self):
        (self.root / "TS3Patch.asi").write_bytes(b"fixture")
        (self.root / "xcpt-PRIVATE.txt").write_text(
            'type: ACCESS_VIOLATION reading address 0x00000014\n'
            'address: 0x1234 "C:\\PRIVATE\\TS3W.exe":0x0001:0x001eb091\n')
        text = report(self.saves, self.root)
        self.assertIn("ACCESS_VIOLATION", text)
        self.assertIn("0x0001:0x001eb091", text)
        self.assertIn("TS3Patch.asi SHA256/12", text)
        self.assertNotIn("PRIVATE", text)
