import unittest
from unittest.mock import AsyncMock, Mock, patch

from sims3coop.native import NativeHost, NativeRPC
from sims3coop.protocol import ProtocolError


class FrameStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_space_skips_large_allocations(self):
        with patch("sims3coop.native.read_slot", return_value=(2, "STATE|123|1|101|500|Test||0")):
            memory = Mock(supports_bulk=False, prefer_pages=True)
            rpc = NativeRPC(memory)
            rpc.call = AsyncMock(return_value="frames=paged")
            await rpc.prepare_frames()
            rpc.call.assert_awaited_once_with("info")
            memory.locate.assert_not_called()

    async def test_incomplete_block_set_stops_join(self):
        with patch("sims3coop.native.read_slot", return_value=(2, "STATE|123|1|101|500|Test||0")):
            memory = Mock(supports_bulk=False, prefer_pages=True, allow_blocks=True)
            rpc = NativeRPC(memory)
            rpc.call = AsyncMock(return_value="frames=ready")
            with self.assertRaises(ProtocolError):
                await rpc.prepare_frames()
            rpc.call.assert_awaited_once_with("info", ["blocks"])
            memory.locate.assert_called_once()

    async def test_host_negotiates_slicing_without_changing_legacy_bulk(self):
        state = (2, "STATE|123|1|101|500|Test||0")
        for info, operation in (("backend-v5\tframes=ready", "catalog_bulk"),
                                ("backend-v5\tcatalog=sliced-v1\tframes=ready", "catalog_sliced")):
            with self.subTest(info=info), patch("sims3coop.native.read_slot", return_value=state):
                memory = Mock(supports_bulk=True)
                host = NativeHost(memory, ".")
                host.rpc.call = AsyncMock(side_effect=[info, "host", "2"])
                host.decode_catalog = Mock()
                await host.initialize()
                await host.capture()
                self.assertEqual(host.rpc.call.await_args.args, (operation,))
                memory.read_bulk.assert_called_once_with(host.rpc.epoch, 2)
                host.decode_catalog.assert_called_once_with(memory.read_bulk.return_value)

    async def test_rescan_only_after_explicit_confirmation(self):
        state = (2, "STATE|123|1|101|500|Test||0")
        for reply, count in (("frames=paged", 0), ("backend-v5", 0), ("backend-v5\tframes=ready", 1)):
            with self.subTest(reply=reply), patch("sims3coop.native.read_slot", return_value=state):
                memory = Mock(supports_bulk=False)
                memory.locate.side_effect = lambda: setattr(memory, "supports_bulk", True)
                rpc = NativeRPC(memory)
                rpc.call = AsyncMock(return_value=reply)
                await rpc.prepare_frames()
                rpc.call.assert_awaited_once_with("info", ["frames"])
                self.assertEqual(memory.locate.call_count, count)
                memory.supports_bulk = True
                await rpc.prepare_frames()
                self.assertEqual(memory.locate.call_count, count)

    async def test_wrong_world_after_negotiation_blocks_join(self):
        initial = (2, "STATE|123|1|101|500|Test||0")
        for current in (None, (4, "STATE|999|2|101|500|Test||0"), (4, "STATE|123|2|202|500|Test||0")):
            with self.subTest(current=current), patch("sims3coop.native.read_slot", side_effect=[initial, None, current]):
                memory = Mock(supports_bulk=False)
                memory.locate.side_effect = lambda: setattr(memory, "supports_bulk", True)
                rpc = NativeRPC(memory)
                rpc.call = AsyncMock(return_value="frames=ready")
                with self.assertRaises(ProtocolError):
                    await rpc.prepare_frames()
