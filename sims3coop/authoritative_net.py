"""Protocol v2 server: one host engine, two input owners, durable commands/saves."""
import asyncio
import base64
import hashlib
import hmac
import logging
from pathlib import Path
import secrets
import time

from .authority import Authority
from .checkpoints import CheckpointStore
from .journal import Journal
from .protocol import Channel, ProtocolError, SessionBusy, mac, read_json, write_json
from .session import fingerprint
from .transfer import receive_message, send_message

LOG = logging.getLogger("sims3coop")


class AuthoritativeServer:
    def __init__(self, config, folder):
        self.config, self.folder = config, Path(folder)
        self.journal = Journal(self.folder / "commands.sqlite3")
        self.journal.bind(config["session"], fingerprint(config["manifest"]))
        self.authority = Authority(self.journal, allow_shared=config.get("allow_shared", False))
        self.store = CheckpointStore(self.folder / "checkpoints", self.journal)
        self.tasks, self.players = set(), {}
        self.update_queues = {}
        self.dirty = set()

    def wake(self, player):
        # A pending reply already wakes the sender. Keep its FIFO order
        # and coalesce bursts of changes into one fresh authority view.
        queue = self.update_queues.get(player)
        if queue is not None:
            self.dirty.add(player)
            if queue.empty():
                queue.put_nowait(None)

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        player = None
        channel = None
        sender = None
        replies = asyncio.Queue(maxsize=32)
        after = 0
        try:
            nonce = secrets.token_hex(32)
            await write_json(writer, {"type": "challenge", "nonce": nonce, "protocol": 2})
            hello = await read_json(reader)
            proof = hello.pop("proof", "")
            candidate = hello.get("player")
            key_hex = self.config["keys"].get(candidate) if isinstance(candidate, str) else None
            if not key_hex:
                raise ProtocolError("unknown player")
            key = bytes.fromhex(key_hex)
            if not isinstance(proof, str) or not hmac.compare_digest(proof, mac(key, {"nonce": nonce, "hello": hello})):
                raise ProtocolError("authentication failed")
            if hello.get("protocol") != 2 or hello.get("session") != self.config["session"] or hello.get("fingerprint") != fingerprint(self.config["manifest"]):
                raise ProtocolError("session, save, content or protocol mismatch")
            channel = Channel(reader, writer, hmac.new(key, nonce.encode("ascii"), hashlib.sha256).digest())
            if hello.get("probe") is True:
                # No player lease, world, heartbeat, speed vote or disconnect pause.
                await channel.send({"type": "probe", "allow_shared": self.authority.allow_shared})
                return
            self.authority.attach(candidate, hello.get("household"))
            player = candidate
            self.players[player] = writer
            channel.compact_world = hello.get("compact_world") == 1
            await channel.send({"type": "welcome", "mode": "host-authoritative-v2", "household": hello["household"],
                                "compact_world": int(channel.compact_world)})
            LOG.info("Authoritative player %s connected, household %s", player, hello["household"])
            self.update_queues[player] = replies
            receipt_only = False

            async def updates():
                sent_revision = None
                while True:
                    # Reliable responses cannot be overwritten by a newer snapshot.
                    while not replies.empty():
                        reply = replies.get_nowait()
                        if reply is not None:
                            await send_message(channel, reply)
                    self.dirty.discard(player)
                    waiting = player == "two" and self.authority.parked
                    reuse = channel.compact_world and sent_revision == self.authority.revision and bool(sent_revision)
                    view = self.authority.view(player, after, include_world=not (reuse or receipt_only or waiting))
                    if receipt_only and self.authority.world:
                        # The native host already owns the full frame. It only
                        # needs the accepted epoch to acknowledge the revision.
                        view["world"] = {"epoch": self.authority.world["epoch"]}
                        view["host_receipt"] = True
                    elif reuse and not waiting:
                        view["reuse_world"] = True
                    await send_message(channel, view)
                    sent_revision = None if waiting else view["revision"]
                    # Keep the world cadence independent from file transfer.
                    # A queued save chunk should not wait a full world tick.
                    deadline = time.monotonic() + 0.25
                    while (remaining := deadline - time.monotonic()) > 0:
                        try:
                            reply = await asyncio.wait_for(replies.get(), remaining)
                        except TimeoutError:
                            break
                        if reply is None:
                            break
                        await send_message(channel, reply)
                        if player in self.dirty:
                            break

            sender = asyncio.create_task(updates())
            last_host_frame = 0
            while True:
                if sender.done():
                    sender.result()
                body = await receive_message(channel)
                kind = body.get("type")
                if kind == "host_world":
                    # TCP can deliver multiple frames together after a stall.
                    # Pace this reader without dropping the host or blocking
                    # other clients. Epoch and tick validation still applies.
                    remaining = last_host_frame + .075 - time.monotonic()
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                    self.authority.publish(player, body["world"], body["capabilities"])
                    receipt_only = body.get("host_receipt") is True
                    last_host_frame = time.monotonic()
                    if receipt_only:
                        self.wake("two")
                elif kind == "host_idle":
                    if not receipt_only:
                        raise ProtocolError("host receipts not negotiated")
                    self.authority.idle_host(player, body["epoch"], body["revision"])
                elif kind == "applied":
                    self.authority.acknowledge(player, body["epoch"], body["revision"])
                elif kind == "intent":
                    try:
                        command = self.authority.submit(player, body["request"], body["epoch"], body["action"])
                        self.wake("one")
                        replies.put_nowait({"type": "accepted", "command": command})
                    except ProtocolError as exc:
                        replies.put_nowait({"type": "rejected", "request": body.get("request"),
                                             "retryable": isinstance(exc, SessionBusy), "message": str(exc)})
                elif kind == "outcome":
                    self.authority.outcome(player, body["serial"], body["epoch"], body["status"], body["result"])
                    self.wake("two")
                elif kind == "speed":
                    try:
                        self.authority.vote_speed(player, body["speed"])
                        self.wake("one")
                    except ProtocolError as exc:
                        replies.put_nowait({"type": "rejected", "message": str(exc)})
                elif kind == "checkpoint":
                    try:
                        self.authority.request_checkpoint(player, body["request"])
                    except ProtocolError as exc:
                        replies.put_nowait({"type": "rejected", "request": body.get("request"), "message": str(exc)})
                elif kind == "saved":
                    self.authority.saved(player, body["request"], body["epoch"], error=body.get("error"))
                elif kind == "upload_begin":
                    barrier = self.authority.checkpoint
                    if player != "one" or not barrier or barrier["stage"] != "uploading" or body.get("id") != barrier["id"]:
                        raise ProtocolError("no checkpoint upload authorized")
                    metadata = {k: barrier[k] for k in ("id", "epoch", "revision")}
                    self.store.begin(body["id"], body["size"], body["sha256"], metadata)
                elif kind == "upload_chunk":
                    barrier = self.authority.checkpoint
                    if player != "one" or not barrier or barrier["stage"] != "uploading" or body.get("id") != barrier["id"]:
                        raise ProtocolError("only host uploads native saves")
                    try:
                        data = base64.b64decode(body["data"], validate=True)
                    except (ValueError, TypeError) as exc:
                        raise ProtocolError("invalid save chunk") from exc
                    self.store.chunk(body["id"], body["offset"], data)
                elif kind == "upload_end":
                    barrier = self.authority.checkpoint
                    if player != "one" or not barrier or barrier["stage"] != "uploading" or body.get("id") != barrier["id"]:
                        raise ProtocolError("only host commits native saves")
                    digest = self.store.commit(body["id"])
                    self.authority.checkpoint_committed(body["id"], digest)
                elif kind == "download":
                    record = self.journal.db.execute("SELECT id,digest FROM checkpoints WHERE id=?", (body["id"],)).fetchone()
                    if record is None:
                        raise ProtocolError("checkpoint not committed")
                    path = self.store.folder / (record["id"] + ".zip")
                    offset = body.get("offset", 0)
                    if type(offset) is not int or not 0 <= offset < path.stat().st_size:
                        raise ProtocolError("invalid download offset")
                    with path.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read(24576)
                    replies.put_nowait({"type": "download_chunk", "id": record["id"], "offset": offset,
                                       "size": path.stat().st_size, "sha256": record["digest"],
                                       "data": base64.b64encode(data).decode("ascii")})
                elif kind == "results_ack":
                    cursor = body["serial"]
                    if type(cursor) is not int or cursor < after:
                        raise ProtocolError("invalid result cursor")
                    if cursor == after:
                        continue
                    # An accepted/dispatched row cannot be acknowledged away before its outcome.
                    rows = self.journal.results(player, after)
                    if not rows or cursor not in {r["serial"] for r in rows} or any(r["serial"] <= cursor and r["status"] in ("accepted", "dispatched") for r in rows):
                        raise ProtocolError("cannot acknowledge unfinished results")
                    after = cursor
                elif kind != "ping":
                    raise ProtocolError("unsupported authoritative message")
        except (ProtocolError, ValueError, KeyError, TypeError, asyncio.QueueFull) as exc:
            LOG.warning("Authoritative connection rejected: %s", exc)
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            try:
                if channel:
                    await send_message(channel, {"type": "error", "message": str(exc)})
                else:
                    await write_json(writer, {"type": "error", "message": str(exc)})
            except (OSError, EOFError, TimeoutError, ProtocolError):
                pass
        except (EOFError, OSError, TimeoutError):
            pass
        finally:
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            if player:
                self.authority.detach(player)
                self.players.pop(player, None)
                self.update_queues.pop(player, None)
                self.dirty.discard(player)
                self.wake("two" if player == "one" else "one")
                if player == "one" or (self.authority.checkpoint and self.authority.checkpoint["stage"] == "failed"):
                    self.store.abort()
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
        self.store.abort()
        self.journal.close()

    async def run(self, host, port):
        listener = await asyncio.start_server(self.handle, host, port, limit=65536)
        LOG.info("Authoritative server listening on %s:%s", host, port)
        try:
            async with listener:
                await listener.serve_forever()
        finally:
            await self.close()
