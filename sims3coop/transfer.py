"""Bounded application messages fragmented across authenticated protocol frames."""
import base64
import hashlib
import json
import secrets
import zlib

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
    header = {"type": "begin", "id": message}
    if getattr(channel, "compact_world", False) and body.get("type") in ("authority", "host_world"):
        compressed = zlib.compress(data, level=1)
        if len(compressed) < len(data):
            header["uncompressed"] = len(data)
            data = compressed
    await channel.send({**header, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    for offset in range(0, len(data), FRAGMENT):
        await channel.send({"type": "part", "id": message, "offset": offset,
                            "data": base64.b64encode(data[offset:offset + FRAGMENT]).decode("ascii")})
    await channel.send({"type": "end", "id": message})


async def receive_message(channel):
    frame = await channel.receive()
    if frame.get("type") == "message" and isinstance(frame.get("body"), dict):
        return frame["body"]
    compressed = "uncompressed" in frame
    if compressed and (not getattr(channel, "compact_world", False) or type(frame["uncompressed"]) is not int
                       or not FRAGMENT < frame["uncompressed"] <= MAX_WORLD_BYTES):
        raise ProtocolError("invalid decompression size or unsupported codec")
    minimum = 0 if compressed else FRAGMENT
    if frame.get("type") != "begin" or type(frame.get("size")) is not int or not minimum < frame["size"] <= MAX_WORLD_BYTES:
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
    if compressed:
        expected = frame["uncompressed"]
        decoder = zlib.decompressobj()
        try:
            data = decoder.decompress(data, expected + 1)
        except zlib.error as exc:
            raise ProtocolError("invalid compressed world") from exc
        if len(data) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ProtocolError("wrong compressed world size or trailing data")
    try:
        body = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ProtocolError("invalid application JSON") from exc
    if not isinstance(body, dict):
        raise ProtocolError("application object expected")
    return body
