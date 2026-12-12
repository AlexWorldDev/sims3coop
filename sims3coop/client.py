import asyncio
import hashlib
import hmac
import logging
import time

from .mailbox import INBOUND, OUTBOUND, format_apply, parse_state, read_slot, write_slot
from .protocol import Channel, ProtocolError, mac, read_json, write_json
from .server import validate_snapshot
from .session import fingerprint

LOG = logging.getLogger("sims3coop")


async def connect(host, port, invitation, player, household, manifest, *, protocol=1, probe=False):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, limit=65536), 10)
    try:
        challenge = await read_json(reader)
        nonce = challenge.get("nonce")
        if challenge.get("type") != "challenge" or not isinstance(nonce, str) or len(nonce) != 64:
            raise ProtocolError("invalid server challenge")
        if challenge.get("protocol") != protocol:
            raise ProtocolError("server protocol version mismatch")
        key = bytes.fromhex(invitation["secret"])
        hello = {"session": invitation["session"], "player": player,
                 "household": household, "fingerprint": fingerprint(manifest), "protocol": protocol}
        if protocol == 2:
            hello["compact_world"] = 1
            if probe:
                hello["probe"] = True
        await write_json(writer, {**hello, "proof": mac(key, {"nonce": nonce, "hello": hello})})
        derived = hmac.new(key, nonce.encode("ascii"), hashlib.sha256).digest()
        channel = Channel(reader, writer, derived)
        # Pre-auth rejections are deliberately unsigned, so inspect before unpacking.
        first = await read_json(reader)
        if first.get("type") == "error":
            raise ProtocolError(first.get("message", "connection rejected"))
        expected = mac(derived, {"seq": first.get("seq"), "body": first.get("body")})
        if type(first.get("seq")) is not int or first["seq"] != 1 or not isinstance(first.get("body"), dict) or not isinstance(first.get("mac"), str) or not hmac.compare_digest(first["mac"], expected):
            raise ProtocolError("server authentication failed")
        if first["body"].get("type") == "error":
            raise ProtocolError(first["body"]["message"])
        if probe:
            if first["body"].get("type") != "probe" or type(first["body"].get("allow_shared")) is not bool:
                raise ProtocolError("server does not support a room check")
            writer.close()
            await writer.wait_closed()
            return first["body"]
        if first["body"].get("type") != "welcome":
            raise ProtocolError("welcome expected")
        channel.received = 1
        channel.compact_world = protocol == 2 and first["body"].get("compact_world") == 1
        return channel
    except BaseException:
        writer.close()
        await writer.wait_closed()
        raise


async def run_game(host, port, invitation, player, manifest, memory):
    first = read_slot(memory, OUTBOUND)
    if not first:
        raise ValueError("The mod has not produced a snapshot yet")
    state = parse_state(first[1])
    household, epoch = state["household"], state["epoch"]
    channel = await connect(host, port, invitation, player, household, manifest)
    LOG.info("Connected as %s, household %s (%s)", player, state["name"], household)
    LOG.info("Position/funds prototype. Use Normal speed; full gameplay is not synchronized.")
    incoming_seq = 2
    old = read_slot(memory, INBOUND)
    if old:
        incoming_seq = old[0] + 2
    latest = {"households": []}
    last_world = time.monotonic()
    last_change = time.monotonic()
    last_seq = None
    last_missing = None

    async def receive():
        nonlocal latest, last_world
        while True:
            body = await channel.receive()
            if body.get("type") == "error":
                raise ProtocolError(body["message"])
            if body.get("type") != "world":
                raise ProtocolError("invalid server message")
            households = body.get("households")
            if not isinstance(households, list) or len(households) > 1:
                raise ProtocolError("invalid world")
            for snapshot in households:
                if snapshot.get("household") == household:
                    raise ProtocolError("server tried to overwrite local household")
                validate_snapshot(snapshot, snapshot.get("household"))
            latest, last_world = body, time.monotonic()

    receiver = asyncio.create_task(receive())
    try:
        while True:
            if receiver.done():
                receiver.result()
            if time.monotonic() - last_world > 5:
                raise TimeoutError("Server heartbeat lost")
            item = read_slot(memory, OUTBOUND)
            if item and item[0] != last_seq:
                last_seq, last_change = item[0], time.monotonic()
                state = parse_state(item[1])
                if state["epoch"] != epoch or state["household"] != household:
                    raise ValueError("World or active household changed; reconnect to a new session")
                if state["missing"] != last_missing:
                    last_missing = state["missing"]
                    if last_missing:
                        LOG.warning("Remote sims not instantiated locally: %s; positions skipped", last_missing)
                body = {k: state[k] for k in ("tick", "household", "funds", "sims")}
                validate_snapshot(body, household)
                await channel.send({"type": "snapshot", **body})
            else:
                await channel.send({"type": "ping"})
            if time.monotonic() - last_change > 5:
                raise TimeoutError("Game mod heartbeat stopped or its managed mailbox moved; reconnect")
            write_slot(memory, INBOUND, incoming_seq, format_apply(epoch, household, latest))
            incoming_seq += 2
            await asyncio.sleep(0.25)
    finally:
        # Release remote autonomy on a normal exit; the mod also has a 3s watchdog.
        try:
            write_slot(memory, INBOUND, incoming_seq, format_apply(epoch, household, {"households": []}))
        except (OSError, ValueError):
            pass
        receiver.cancel()
        await asyncio.gather(receiver, return_exceptions=True)
        channel.writer.close()
        await channel.writer.wait_closed()
