"""Bounded application messages fragmented across authenticated protocol frames."""
import base64
import hashlib
import json
import secrets

from .protocol import ProtocolError, canonical
from .world import MAX_WORLD_BYTES

FRAGMENT = 24576


async def send_message(channel, body):
    data = canonical(body)
    if len(data) > MAX_WORLD_BYTES:
        raise ProtocolError("application message too large")
    if len(data) <= FRAGMENT:
        await channel.send({"type": "message", "body": body})
        return
    message = secrets.token_hex(16)
    await channel.send({"type": "begin", "id": message, "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest()})
    for offset in range(0, len(data), FRAGMENT):
        await channel.send({"type": "part", "id": message, "offset": offset,
                            "data": base64.b64encode(data[offset:offset + FRAGMENT]).decode("ascii")})
    await channel.send({"type": "end", "id": message})


async def receive_message(channel):
    frame = await channel.receive()
    if frame.get("type") == "message" and isinstance(frame.get("body"), dict):
        return frame["body"]
    if frame.get("type") != "begin" or type(frame.get("size")) is not int or not FRAGMENT < frame["size"] <= MAX_WORLD_BYTES:
        raise ProtocolError("invalid message header")
    data = bytearray()
    while len(data) < frame["size"]:
        part = await channel.receive()
        if part.get("type") != "part" or part.get("id") != frame.get("id") or type(part.get("offset")) is not int or part["offset"] != len(data):
            raise ProtocolError("invalid fragment sequence")
        try:
            chunk = base64.b64decode(part["data"], validate=True)
        except (ValueError, KeyError, TypeError) as exc:
            raise ProtocolError("invalid fragment encoding") from exc
        if not 1 <= len(chunk) <= FRAGMENT or len(data) + len(chunk) > frame["size"]:
            raise ProtocolError("invalid fragment size")
        data.extend(chunk)
    end = await channel.receive()
    if end.get("type") != "end" or end.get("id") != frame.get("id") or hashlib.sha256(data).hexdigest() != frame.get("sha256"):
        raise ProtocolError("incomplete or corrupt message")
    try:
        body = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ProtocolError("invalid application JSON") from exc
    if not isinstance(body, dict):
        raise ProtocolError("application object expected")
    return body
