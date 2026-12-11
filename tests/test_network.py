import asyncio
import logging
import secrets
import unittest

from sims3coop.client import connect
from sims3coop.protocol import ProtocolError, mac, write_json
from sims3coop.server import Room, Server, validate_snapshot


def invitation():
    return {"session": secrets.token_hex(16), "secret": secrets.token_hex(32),
            "manifest": {"protocol": 1, "game_version": "1.67.2.024037",
                         "save_sha256": "0" * 64, "content_sha256": "1" * 64}}


def snapshot(household="101", tick=1, sim="1001", lot="11"):
    return {"type": "snapshot", "household": household, "tick": tick, "funds": 16000,
            "sims": [{"id": sim, "lot": lot, "position": [12.5, 0, 130.0]}]}


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.room = Room(invitation())
        self.peer = self.room.join("one", "101")

    def test_different_households_and_lots_have_no_distance_limit(self):
        other = self.room.join("two", "202")
        self.room.publish(self.peer, snapshot())
        remote = snapshot("202", sim="2001", lot="909")
        remote["sims"][0]["position"] = [50000, 50, -50000]
        self.room.publish(other, remote)
        self.assertEqual(self.room.view(self.peer)["households"][0]["household"], "202")

    def test_same_household_is_exclusive(self):
        with self.assertRaisesRegex(ProtocolError, "owned"):
            self.room.join("two", "101")

    def test_duplicate_player_is_rejected(self):
        with self.assertRaisesRegex(ProtocolError, "already connected"):
            self.room.join("one", "202")

    def test_cannot_publish_for_partner(self):
        with self.assertRaisesRegex(ProtocolError, "another household"):
            self.room.publish(self.peer, snapshot("202"))

    def test_stale_snapshot_rejected(self):
        self.room.publish(self.peer, snapshot())
        with self.assertRaisesRegex(ProtocolError, "stale"):
            self.room.publish(self.peer, snapshot())

    def test_snapshot_flood_is_rejected(self):
        self.room.publish(self.peer, snapshot())
        with self.assertRaisesRegex(ProtocolError, "rate"):
            self.room.publish(self.peer, snapshot(tick=2))

    def test_disconnect_clears_state_but_reserves_household(self):
        self.room.publish(self.peer, snapshot())
        self.room.leave(self.peer)
        self.assertFalse(self.room.latest)
        with self.assertRaises(ProtocolError):
            self.room.join("two", "101")
        rejoined = self.room.join("one", "101")
        self.room.publish(rejoined, snapshot(tick=0))

    def test_sim_cannot_be_written_by_two_households(self):
        other = self.room.join("two", "202")
        self.room.publish(self.peer, snapshot())
        with self.assertRaisesRegex(ProtocolError, "sim already"):
            self.room.publish(other, snapshot("202"))

    def test_slow_consumer_queue_keeps_only_latest_world(self):
        for _ in range(1000):
            self.room.notify()
        self.assertEqual(self.peer.queue.qsize(), 1)

    def test_malformed_snapshot_variants(self):
        for key, value in (("tick", True), ("tick", -1), ("funds", 1e30), ("sims", None)):
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                validate_snapshot({**snapshot(), key: value}, "101")
        for position in ([float("nan"), 0, 0], [1e10, 0, 0], [True, 0, 0], [0, 1]):
            body = snapshot()
            body["sims"][0]["position"] = position
            with self.subTest(position=position), self.assertRaises(ProtocolError):
                validate_snapshot(body, "101")

    def test_ids_are_strings_to_preserve_all_64_bits(self):
        body = snapshot(sim="18446744073709551615")
        self.assertEqual(validate_snapshot(body, "101")["sims"][0]["id"], body["sims"][0]["id"])
        for sid in (123, "0", "01", "18446744073709551616", "１２"):
            body = snapshot(sim=sid)
            with self.subTest(sid=sid), self.assertRaises(ProtocolError):
                validate_snapshot(body, "101")


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.getLogger("sims3coop").setLevel(logging.CRITICAL)
        self.invite = invitation()
        self.server = Server(self.invite)
        self.listener = await asyncio.start_server(self.server.handle, "127.0.0.1", 0, limit=65536)
        self.port = self.listener.sockets[0].getsockname()[1]
        self.channels = []

    async def asyncTearDown(self):
        for channel in self.channels:
            channel.writer.close()
            await channel.writer.wait_closed()
        self.listener.close()
        await self.listener.wait_closed()
        await self.server.close()

    async def join(self, player="one", household="101", invite=None, manifest=None):
        channel = await connect("127.0.0.1", self.port, invite or self.invite,
                                player, household, manifest or self.invite["manifest"])
        self.channels.append(channel)
        return channel

    async def until(self, channel, predicate):
        async def loop():
            while True:
                body = await channel.receive()
                if predicate(body):
                    return body
        return await asyncio.wait_for(loop(), 3)

    async def test_real_tcp_exchange_and_disconnect(self):
        one = await self.join()
        two = await self.join("two", "202")
        await one.send(snapshot())
        view = await self.until(two, lambda b: bool(b.get("households")))
        self.assertEqual(view["households"][0]["sims"][0]["position"], [12.5, 0, 130])
        one.writer.close()
        await one.writer.wait_closed()
        view = await self.until(two, lambda b: len(b.get("peers", [])) == 1)
        self.assertEqual(view["households"], [])

    async def test_wrong_secret(self):
        wrong = {**self.invite, "secret": "a" * 64}
        with self.assertRaisesRegex(ProtocolError, "authentication failed"):
            await self.join(invite=wrong)
        self.assertFalse(self.server.room.peers)

    async def test_save_and_content_mismatch(self):
        for key in ("save_sha256", "content_sha256", "game_version"):
            manifest = {**self.invite["manifest"], key: "different"}
            with self.subTest(key=key), self.assertRaisesRegex(ProtocolError, "mismatch"):
                await self.join(manifest=manifest)

    async def test_replay_is_rejected(self):
        one = await self.join()
        body = {"type": "ping"}
        frame = {"seq": 1, "body": body}
        signed = {**frame, "mac": mac(one.key, frame)}
        await write_json(one.writer, signed)
        await write_json(one.writer, signed)
        rejected = await self.until(one, lambda b: b.get("type") == "error")
        self.assertIn("sequence", rejected["message"])

    async def test_tampered_frame_is_rejected(self):
        one = await self.join()
        await write_json(one.writer, {"seq": 1, "body": {"type": "ping"}, "mac": "0" * 64})
        rejected = await self.until(one, lambda b: b.get("type") == "error")
        self.assertIn("signature", rejected["message"])

    async def test_forged_household_is_rejected_on_network(self):
        one = await self.join()
        await one.send(snapshot("202"))
        rejected = await self.until(one, lambda b: b.get("type") == "error")
        self.assertIn("another household", rejected["message"])
