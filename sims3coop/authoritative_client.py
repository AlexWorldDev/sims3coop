"""Protocol v2 client with reliable intents, host execution and save transfer."""
import asyncio
import base64
import inspect
import logging
from pathlib import Path
import secrets
import time
import tempfile

from .checkpoints import make_archive, restore_archive, verify_archive
from .world import REQUEST
from .client import connect
from .protocol import ProtocolError, SessionBusy
from .transfer import receive_message, send_message


async def resolve(value):
    return await value if inspect.isawaitable(value) else value


def gameplay_ready(view):
    barrier = view.get("checkpoint") if view else None
    return bool(view and view.get("world") and view["status"] == "ready"
                and (not barrier or barrier["stage"] in ("complete", "failed")))


class AuthoritativeClient:
    def __init__(self, channel):
        self.channel = channel
        self.lock = asyncio.Lock()
        self.latest = None
        self.changed = asyncio.Event()
        self.requests, self.downloads = {}, {}
        self.rejections = {}
        self.error = None
        self.result_cursor = 0
        self.last_send = time.monotonic()
        self.display_status = None
        self.receiver = asyncio.create_task(self.receive())

    @classmethod
    async def open(cls, host, port, invitation, household):
        if invitation["manifest"].get("protocol") != 2 or invitation.get("player") not in ("one", "two"):
            raise ValueError("a player-specific protocol v2 invitation is required")
        channel = await connect(host, port, invitation, invitation["player"], household, invitation["manifest"], protocol=2)
        return cls(channel)

    async def send(self, body):
        self.check()
        async with self.lock:
            await send_message(self.channel, body)
            self.last_send = time.monotonic()

    def check(self):
        if self.error:
            raise self.error

    async def receive(self):
        try:
            while True:
                body = await receive_message(self.channel)
                kind = body.get("type")
                if kind == "error":
                    raise ProtocolError(body["message"])
                if kind == "authority":
                    if body.get("reuse_world"):
                        if (not self.channel.compact_world or not self.latest or not self.latest.get("world")
                                or self.latest["revision"] != body["revision"] or body.get("world") is not None):
                            raise ProtocolError("missing baseline for repeated world revision")
                        body["world"] = self.latest["world"]
                    self.latest = body
                    status = (body["status"], body.get("household"), body.get("speed"),
                              (body.get("checkpoint") or {}).get("stage"), body.get("players", "?"))
                    if status != self.display_status:
                        self.display_status = status
                        logging.getLogger("sims3coop").info(
                            "Игроков %s/2 · семья %s · %s · скорость %s · сохранение %s", status[4], status[1],
                            "готово" if status[0] == "ready" else "ожидание синхронизации",
                            status[2], status[3] or "—")
                    for outcome in body["results"]:
                        future = self.requests.get(outcome["request"])
                        if future and not future.done() and outcome["status"] in ("completed", "failed", "uncertain"):
                            future.set_result(outcome)
                    cursor = self.result_cursor
                    for outcome in body["results"]:
                        if outcome["status"] not in ("completed", "failed", "uncertain"):
                            break
                        cursor = outcome["serial"]
                    if cursor > self.result_cursor:
                        await self.send({"type": "results_ack", "serial": cursor})
                        self.result_cursor = cursor
                    # The simulation can be blocked on a slow native save.
                    # Keep TCP alive without acknowledging an unapplied frame.
                    if time.monotonic() - self.last_send >= 4:
                        await self.send({"type": "ping"})
                    self.changed.set()
                elif kind == "rejected":
                    future = self.requests.get(body.get("request"))
                    if future and not future.done():
                        error_type = SessionBusy if body.get("retryable") is True else ProtocolError
                        future.set_exception(error_type(body["message"]))
                    elif body.get("request") is not None:
                        self.rejections[body["request"]] = body["message"]
                    self.changed.set()
                elif kind == "download_chunk":
                    future = self.downloads.get((body["id"], body["offset"]))
                    if future and not future.done():
                        future.set_result(body)
                elif kind == "accepted":
                    outcome = body["command"]
                    future = self.requests.get(outcome["request"])
                    if future and not future.done() and outcome["status"] in ("completed", "failed", "uncertain"):
                        future.set_result(outcome)
                else:
                    raise ProtocolError("unexpected authoritative response")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = exc
            for future in [*self.requests.values(), *self.downloads.values()]:
                if not future.done():
                    future.set_exception(exc)
            self.changed.set()

    async def wait_world(self, predicate=lambda view: bool(view.get("world")), timeout=10):
        async def wait():
            while True:
                self.check()
                self.changed.clear()
                if self.latest and predicate(self.latest):
                    return self.latest
                await self.changed.wait()
        return await asyncio.wait_for(wait(), timeout)

    async def applied(self, view):
        await self.send({"type": "applied", "epoch": view["world"]["epoch"], "revision": view["revision"]})

    async def intent(self, action, request=None, timeout=15, *, expected_epoch=None):
        view = await self.wait_world(gameplay_ready, timeout=timeout)
        if expected_epoch is not None and view["world"]["epoch"] != expected_epoch:
            raise ProtocolError("host world changed before input submission")
        request = request or secrets.token_hex(16)
        if request in self.requests:
            raise ValueError("intent already pending on this client")
        future = self.requests[request] = asyncio.get_running_loop().create_future()
        try:
            await self.send({"type": "intent", "request": request, "epoch": view["world"]["epoch"], "action": action})
            return await asyncio.wait_for(future, timeout)
        finally:
            self.requests.pop(request, None)

    async def vote_speed(self, speed):
        await self.send({"type": "speed", "speed": speed})

    async def checkpoint(self, request=None, timeout=300):
        request = request or secrets.token_hex(16)
        await self.send({"type": "checkpoint", "request": request})
        view = await self.wait_world(lambda v: request in self.rejections or (bool(v.get("checkpoint")) and v["checkpoint"]["id"] == request and
                                     v["checkpoint"]["stage"] in ("complete", "failed")), timeout)
        if request in self.rejections:
            raise ProtocolError(self.rejections.pop(request))
        if view["checkpoint"]["stage"] == "failed":
            raise ProtocolError(view["checkpoint"].get("error", "checkpoint failed"))
        return view["checkpoint"]

    async def upload(self, cid, archive, info):
        await self.send({"type": "upload_begin", "id": cid, "size": info["size"], "sha256": info["sha256"]})
        with Path(archive).open("rb") as stream:
            offset = 0
            while data := stream.read(24576):
                await self.send({"type": "upload_chunk", "id": cid, "offset": offset,
                                 "data": base64.b64encode(data).decode("ascii")})
                offset += len(data)
        await self.send({"type": "upload_end", "id": cid})

    async def download(self, cid, target):
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        offset, size, digest = 0, None, None
        with target.open("xb") as output:
            while size is None or offset < size:
                key = (cid, offset)
                future = self.downloads[key] = asyncio.get_running_loop().create_future()
                try:
                    await self.send({"type": "download", "id": cid, "offset": offset})
                    chunk = await asyncio.wait_for(future, 15)
                finally:
                    self.downloads.pop(key, None)
                data = base64.b64decode(chunk["data"], validate=True)
                if not data or chunk["offset"] != offset or (size is not None and (size != chunk["size"] or digest != chunk["sha256"])):
                    raise ProtocolError("invalid checkpoint download")
                size, digest = chunk["size"], chunk["sha256"]
                if not 0 < size <= 2 * 1024**3 or offset + len(data) > size:
                    raise ProtocolError("checkpoint download exceeds size bound")
                output.write(data)
                offset += len(data)
        from .checkpoints import digest_file, verify_archive
        if await asyncio.to_thread(digest_file, target) != digest:
            raise ProtocolError("downloaded checkpoint hash mismatch")
        await asyncio.to_thread(verify_archive, target)
        return digest

    async def recover_copy(self, directory):
        """Recover the last committed save outside of the running game."""
        state = self.latest or {}
        checkpoint = state.get("checkpoint") or {}
        cid = checkpoint.get("id")
        if (checkpoint.get("stage") != "complete" or not isinstance(cid, str)
                or not REQUEST.fullmatch(cid) or checkpoint.get("epoch") != (state.get("world") or {}).get("epoch")):
            raise ProtocolError("Нет готового сохранения для текущего города")
        folder = Path(directory)
        destination = folder / ("Coop_" + cid + ".sims3")
        if destination.exists():
            raise FileExistsError("Копия уже существует. Перезапись запрещена.")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            archive = Path(temp) / "download.zip"
            digest = await self.download(cid, archive)
            if digest != checkpoint["sha256"]:
                raise ProtocolError("Сохранение не совпадает с подтверждённой копией")
            manifest = await asyncio.to_thread(verify_archive, archive)
            if manifest["metadata"] != {key: checkpoint[key] for key in ("id", "epoch", "revision")}:
                raise ProtocolError("Неверная версия сохранения")
            await asyncio.to_thread(restore_archive, archive, destination, digest)
        return destination

    async def close(self):
        self.receiver.cancel()
        await asyncio.gather(self.receiver, return_exceptions=True)
        self.channel.writer.close()
        await self.channel.writer.wait_closed()


async def run_host(client, engine, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    speed = None
    saved = set()
    compact_host = getattr(engine, "sliced_catalog", False) is True
    try:
        while True:
            client.check()
            view = client.latest
            target_speed = view["speed"] if view else 0
            if target_speed != speed:
                await resolve(engine.speed(target_speed))
                speed = target_speed
            if view:
                vote = None
                if gameplay_ready(view) and hasattr(engine, "poll_speed"):
                    vote = await engine.poll_speed()
                    if vote is not None:
                        await client.vote_speed(vote)
                        await engine.ack_speed(vote)
                # Polling the game yields to the network. Handle any click
                # received during the poll before starting the next scan.
                if compact_host and client.latest:
                    view = client.latest
                if (compact_host and view.get("host_receipt") and gameplay_ready(view) and
                        view["players"] == 1 and not view["commands"] and target_speed == 0 and
                        vote is None and engine.world and engine.world["clock"]["speed"] == 0):
                    await client.send({"type": "host_idle", "epoch": view["world"]["epoch"],
                                       "revision": view["revision"]})
                    await asyncio.sleep(0.25)
                    continue
                if view.get("world"):
                    await client.applied(view)
                for command in view["commands"]:
                    result = await resolve(engine.execute(command))
                    await client.send({"type": "outcome", "serial": command["serial"], "epoch": command["epoch"], **result})
                barrier = view.get("checkpoint")
                if barrier and barrier["stage"] == "saving" and barrier["id"] not in saved:
                    saved.add(barrier["id"])
                    try:
                        native_folder = await resolve(engine.save(barrier["id"]))
                        metadata = {k: barrier[k] for k in ("id", "epoch", "revision")}
                        path = folder / (barrier["id"] + ".zip")
                        info = await asyncio.to_thread(make_archive, native_folder, path, metadata)
                    except (ValueError, OSError, ProtocolError, TimeoutError) as exc:
                        await client.send({"type": "saved", "request": barrier["id"], "epoch": barrier["epoch"], "error": str(exc)[:1024]})
                    else:
                        await client.send({"type": "saved", "request": barrier["id"], "epoch": barrier["epoch"]})
                        await client.upload(barrier["id"], path, info)
            if hasattr(engine, "step"):
                await resolve(engine.step())
            # A vote or disconnect can arrive while a native command runs.
            # Apply the latest effective speed before a potentially long scan.
            if compact_host and client.latest and client.latest["speed"] != speed:
                target_speed = client.latest["speed"]
                await resolve(engine.speed(target_speed))
                speed = target_speed
            world = await resolve(engine.capture())
            if world["clock"]["speed"] != target_speed:
                speed = None
            await client.send({"type": "host_world", "world": world, "capabilities": engine.capabilities,
                               "host_receipt": compact_host})
            if compact_host:
                # Wake for a new click or a speed change, never for a repeat
                # of the command whose outcome is still in flight.
                handled = {c["serial"] for c in view["commands"]} if view else set()
                try:
                    await client.wait_world(lambda v: v["speed"] != target_speed or
                                            any(c["serial"] not in handled for c in v["commands"]),
                                            timeout=0.25)
                except TimeoutError:
                    pass
            else:
                await asyncio.sleep(0.25)
    finally:
        # A lost connection leaves the authoritative engine paused.
        await resolve(engine.speed(0))


async def run_mirror(client, mirror):
    last = -1
    while True:
        view = await client.wait_world(lambda v: v["revision"] != last and bool(v["world"]), timeout=None)
        await resolve(mirror.apply(view["world"], view["revision"]))
        # Native implementations may only acknowledge once ALL required fields applied.
        await client.applied(view)
        last = view["revision"]


async def run_native_guest(client, mirror):
    async def apply_worlds():
        last = -1
        while True:
            view = await client.wait_world(lambda v: v["revision"] != last and bool(v["world"]), timeout=None)
            if "presentation-sacs-v1" not in view["capabilities"]:
                raise ProtocolError("host has no native presentation stream adapter")
            await mirror.apply(view["world"], view["revision"])
            await client.applied(view)
            last = view["revision"]
    async def forward_input():
        while mirror.epoch is None:
            client.check()
            await asyncio.sleep(0.05)
        while True:
            client.check()
            if not gameplay_ready(client.latest):
                await asyncio.sleep(0.1)
                continue
            if getattr(mirror, "combined_controls", False) is True:
                vote, inputs = await mirror.controls()
            else:
                vote = int(await mirror.rpc.call("poll_speed"))
                inputs = await mirror.inputs()
            if vote >= 0:
                await client.vote_speed(vote)
                await mirror.rpc.call("ack_speed", [vote])
            for sequence, action in inputs:
                if not gameplay_ready(client.latest):
                    break
                # Stable across retries/reconnects in the same loaded guest world.
                request = "guest-" + mirror.rpc.epoch + "-" + str(sequence)
                try:
                    result = await client.intent(action, request=request, expected_epoch=mirror.epoch)
                    if result["status"] != "completed":
                        logging.getLogger("sims3coop").warning("Host refused input %s: %s", sequence, result["result"])
                except (SessionBusy, TimeoutError):
                    # The next poll starts at this same unacknowledged input.
                    # Do not let a later click overtake it or mint a new ID.
                    client.check()
                    await asyncio.sleep(0.25)
                    break
                except ProtocolError as exc:
                    client.check()  # a broken channel must not acknowledge unknown outcomes
                    if client.latest["world"]["epoch"] != mirror.epoch:
                        raise
                    logging.getLogger("sims3coop").warning("Input %s rejected: %s", sequence, exc)
                await mirror.ack_input(sequence)
            await asyncio.sleep(0.05)
    tasks = [asyncio.create_task(apply_worlds()), asyncio.create_task(forward_input())]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await mirror.rpc.call("guest_pause", timeout=3)
        except (OSError, ValueError, TimeoutError):
            pass
