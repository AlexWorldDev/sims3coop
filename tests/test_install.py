from pathlib import Path
import tempfile
import unittest
from sims3coop.install import install, script_keys
from third_party.sims3_mcp.dbpf import PackageWriter, TYPE_S3SA


class InstallTests(unittest.TestCase):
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
