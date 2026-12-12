from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from sims3coop.install import install, script_keys
from third_party.sims3_mcp.dbpf import PackageWriter, TYPE_S3SA


class InstallTests(unittest.TestCase):
    def test_locked_second_package_rolls_back_first_on_upgrade_and_fresh_install(self):
        names = ["Sims3Coop.experimental.package", "Sims3Coop.engine-gates.experimental.package"]
        replace = Path.replace
        def lock_engine(path, target):
            if target.name == names[1]:
                raise PermissionError("locked by another application")
            return replace(path, target)
        for upgrade in (True, False):
            with self.subTest(upgrade=upgrade), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                dist, mods = root / "dist", root / "Mods"
                packages = mods / "Packages"
                dist.mkdir()
                packages.mkdir(parents=True)
                for i, name in enumerate(names):
                    writer = PackageWriter()
                    writer.add(TYPE_S3SA, 0, i, b"fixture")
                    writer.save(str(dist / name))
                    if upgrade:
                        (packages / name).write_bytes(b"previous")
                (root / "scriptCache.package").write_bytes(b"cached")
                with patch.object(Path, "replace", lock_engine), self.assertRaises(PermissionError):
                    install(mods, dist=dist, backups=root / "backup")
                self.assertEqual((root / "scriptCache.package").read_bytes(), b"cached")
                self.assertFalse((mods / "Resource.cfg").exists())
                for name in names:
                    if upgrade:
                        self.assertEqual((packages / name).read_bytes(), b"previous")
                    else:
                        self.assertFalse((packages / name).exists())

    def test_truncated_index_is_rejected_before_unpack(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "malformed.package"
            writer = PackageWriter()
            writer.add(TYPE_S3SA, 0, 100, b"fixture")
            path.write_bytes(writer.build()[:-10])
            with self.assertRaisesRegex(ValueError, "Truncated package index"):
                script_keys(path)

    def test_install_preserves_cfg_and_backs_up_cache_and_prior_builds(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); dist = root / "dist"; dist.mkdir()
            for index, name in enumerate(("Sims3Coop.experimental.package", "Sims3Coop.engine-gates.experimental.package")):
                writer = PackageWriter(); writer.add(TYPE_S3SA, 0, index + 10, b"fixture"); writer.save(str(dist / name))
            mods = root / "user/Mods"; mods.mkdir(parents=True)
            cfg = "Priority 500\nPackedFile Packages/*.package\n"
            (mods / "Resource.cfg").write_text(cfg)
            (mods.parent / "scriptCache.package").write_bytes(b"old cache")
            packages, backup = install(mods, dist=dist, backups=root / "backups")
            self.assertEqual((backup / "scriptCache.package").read_bytes(), b"old cache")
            self.assertFalse((mods.parent / "scriptCache.package").exists())
            self.assertEqual((mods / "Resource.cfg").read_text(), cfg)
            self.assertEqual(script_keys(packages / "Sims3Coop.experimental.package"), {(TYPE_S3SA, 0, 10)})
            install(mods, dist=dist, backups=root / "backups")
            writer = PackageWriter(); writer.add(TYPE_S3SA, 0, 11, b"other core"); writer.save(str(packages / "other.package"))
            before = (packages / "Sims3Coop.engine-gates.experimental.package").read_bytes()
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                install(mods, dist=dist, backups=root / "backups")
            self.assertEqual((packages / "Sims3Coop.engine-gates.experimental.package").read_bytes(), before)
