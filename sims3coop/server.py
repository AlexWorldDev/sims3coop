"""Authoritative ownership and snapshot relay; it does not simulate the Sims engine."""
import asyncio
import hashlib
import hmac
import logging
import math
import secrets
import time
from dataclasses import dataclass

from .protocol import Channel, ProtocolError, canonical, mac, read_json, write_json
from .session import fingerprint

LOG = logging.getLogger("sims3coop")


def identifier(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ProtocolError("expected decimal string ID")
    if not 0 < int(value) <= 0xFFFFFFFFFFFFFFFF or str(int(value)) != value:
        raise ProtocolError("invalid ID")
    return value


def validate_snapshot(body, household):
    identifier(household)
    if body.get("household") != household:
        raise ProtocolError("cannot write another household")
    seq, funds, sims = body.get("tick"), body.get("funds"), body.get("sims")
    if type(seq) is not int or not 0 <= seq < 2**53:
        raise ProtocolError("invalid tick")
    if type(funds) is not int or not -100000000 <= funds <= 100000000:
        raise ProtocolError("invalid funds")
    if not isinstance(sims, list) or len(sims) > 24:
        raise ProtocolError("too many sims")
    seen = set()
    for sim in sims:
        if not isinstance(sim, dict):
            raise ProtocolError("invalid sim")
        sid = identifier(sim.get("id"))
        if sid in seen:
            raise ProtocolError("duplicate sim")
        seen.add(sid)
        identifier(sim.get("lot")) if sim.get("lot") != "0" else None
        pos = sim.get("position")
        if not isinstance(pos, list) or len(pos) != 3 or any(
            type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1000000 for x in pos
        ):
            raise ProtocolError("invalid position")
    # Do not forward arbitrary fields as commands to a game process.
    return {"household": household, "tick": seq, "funds": funds,
            "sims": [{k: s[k] for k in ("id", "lot", "position")} for s in sims]}


@dataclass
class Peer:
    player: str
    household: str
    queue: asyncio.Queue
    tick: int = -1
    last_publish: float = 0


class Room:
    def __init__(self, invitation):
        self.invitation = invitation
        self.peers = {}
        self.latest = {}
        self.leases = {}  # Reservations survive disconnects for the life of this server.
        self.sim_owners = {}

    def join(self, player, household):
        if player not in ("one", "two"):
            raise ProtocolError("player must be one or two")
        identifier(household)
        if player in self.peers:
            raise ProtocolError("player already connected")
        if player in self.leases and self.leases[player] != household:
            raise ProtocolError("reconnect with your reserved household")
        if household in (h for p, h in self.leases.items() if p != player):
            raise ProtocolError("household already owned by other player")
        self.leases[player] = household
        peer = Peer(player, household, asyncio.Queue(maxsize=1))
        self.peers[player] = peer
        return peer

    def leave(self, peer):
        if self.peers.get(peer.player) is peer:
            del self.peers[peer.player]
            # Never keep applying a disconnected player's last position forever.
            self.latest.pop(peer.household, None)

    def publish(self, peer, body):
        snapshot = validate_snapshot(body, peer.household)
        if snapshot["tick"] <= peer.tick:
            raise ProtocolError("stale snapshot")
        now = time.monotonic()
        if now - peer.last_publish < 0.075:
            raise ProtocolError("snapshot rate exceeds 10 Hz")
        for sim in snapshot["sims"]:
            owner = self.sim_owners.get(sim["id"])
            if owner is not None and owner != peer.household:
                raise ProtocolError("sim already belongs to another household")
        for sim in snapshot["sims"]:
            self.sim_owners[sim["id"]] = peer.household
        peer.tick, peer.last_publish = snapshot["tick"], now
        self.latest[peer.household] = snapshot

    def view(self, peer):
        return {"type": "world", "peers": [
            {"player": p.player, "household": p.household} for p in self.peers.values()
        ], "households": [s for h, s in self.latest.items() if h != peer.household]}

    def notify(self):
        for peer in self.peers.values():
            if peer.queue.full():
                peer.queue.get_nowait()
            peer.queue.put_nowait(self.view(peer))


class Server:
    def __init__(self, invitation):
        self.room = Room(invitation)
        self.tasks = set()

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        peer = None
        sender = None
        channel = None
        try:
            nonce = secrets.token_hex(32)
            await write_json(writer, {"type": "challenge", "nonce": nonce, "protocol": 1})
            hello = await read_json(reader)
            proof = hello.pop("proof", "")
            key = bytes.fromhex(self.room.invitation["secret"])
            if not isinstance(proof, str) or not hmac.compare_digest(
                proof, mac(key, {"nonce": nonce, "hello": hello})
            ):
                raise ProtocolError("authentication failed")
            if hello.get("session") != self.room.invitation["session"] or hello.get("fingerprint") != fingerprint(self.room.invitation["manifest"]):
                raise ProtocolError("save, game version, content or session mismatch")
            derived = hmac.new(key, nonce.encode("ascii"), hashlib.sha256).digest()
            channel = Channel(reader, writer, derived)
            peer = self.room.join(hello.get("player"), hello.get("household"))
            await channel.send({"type": "welcome", "household": peer.household,
                                "mode": "experimental-position-funds"})
            LOG.info("%s connected; household %s", peer.player, peer.household)

            async def send_updates():
                while True:
                    await channel.send(await peer.queue.get())

            sender = asyncio.create_task(send_updates())
            self.room.notify()
            while True:
                # Surface failed writes even if the other endpoint is still sending.
                if sender.done():
                    sender.result()
                body = await channel.receive()
                if body.get("type") == "snapshot":
                    self.room.publish(peer, body)
                elif body.get("type") != "ping":
                    raise ProtocolError("unsupported message")
                self.room.notify()
        except (ProtocolError, ValueError, TypeError, KeyError) as exc:
            LOG.warning("Connection rejected: %s", exc)
            # Only the receive loop and sender share a channel. Cancel sender first.
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            try:
                if channel:
                    await channel.send({"type": "error", "message": str(exc)})
                else:
                    await write_json(writer, {"type": "error", "message": str(exc)})
            except (OSError, TimeoutError, ProtocolError):
                pass
        except (EOFError, OSError, TimeoutError):
            pass
        finally:
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            if peer:
                self.room.leave(peer)
                self.room.notify()
                LOG.info("%s disconnected", peer.player)
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            self.tasks.discard(task)

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)

    async def run(self, host, port):
        listener = await asyncio.start_server(self.handle, host, port, limit=65536)
        LOG.info("Listening on %s:%s (two players, experimental prototype)", host, port)
        try:
            async with listener:
                await listener.serve_forever()
        finally:
            await self.close()
