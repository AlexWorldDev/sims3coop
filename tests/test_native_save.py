from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from sims3coop.native import NativeHost
from sims3coop.protocol import ProtocolError


class NativeSaveTests(unittest.IsolatedAsyncioTestCase):
    async def run_save(self, folder, files):
        target = Path(folder) / "Coop_probe.sims3"

        async def save(*args, **kwargs):
            target.mkdir()
            for name, data in files.items():
                (target / name).write_bytes(data)
            return target.name

        rpc = AsyncMock()
        rpc.call.side_effect = save
        with patch("sims3coop.native.NativeRPC", return_value=rpc):
            host = NativeHost(object(), folder)
        return await host.save("probe")

    async def test_native_save_requires_metadata_and_nonempty_world(self):
        for files in ({"world.nhd": b"world"}, {"Meta.data": b"meta"},
                      {"Meta.data": b"", "world.nhd": b"world"},
                      {"Meta.data": b"meta", "world.nhd": b""}):
            with self.subTest(files=list(files)), tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(ProtocolError, "incomplete save"):
                    await self.run_save(folder, files)

    async def test_complete_native_save_is_returned_for_archiving(self):
        with tempfile.TemporaryDirectory() as folder:
            target = await self.run_save(folder, {"Meta.data": b"meta", "world.nhd": b"world"})
            self.assertTrue(target.samefile(Path(folder) / "Coop_probe.sims3"))

    async def test_existing_checkpoint_is_rejected_before_native_rpc(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Coop_probe.sims3"
            target.mkdir()
            (target / "Meta.data").write_bytes(b"existing")
            rpc = AsyncMock()
            with patch("sims3coop.native.NativeRPC", return_value=rpc):
                host = NativeHost(object(), folder)
            with self.assertRaisesRegex(ValueError, "already exists"):
                await host.save("probe")
            rpc.call.assert_not_awaited()
            self.assertEqual((target / "Meta.data").read_bytes(), b"existing")
