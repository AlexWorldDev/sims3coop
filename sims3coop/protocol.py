"""Bounded JSON frames with connection-specific authentication and replay protection."""
import asyncio
import hashlib
import hmac
import json

MAX_FRAME = 65536
PROTOCOL = 1


class ProtocolError(ValueError):
    pass


class SessionBusy(ProtocolError):
    """A valid command can be tried again in the same world after a barrier."""


def canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"),
                      sort_keys=True, allow_nan=False).encode("ascii")


def mac(key, value):
    return hmac.new(key, canonical(value), hashlib.sha256).hexdigest()


async def read_json(reader):
    try:
        raw = await asyncio.wait_for(reader.readline(), 15)
    except (ValueError, asyncio.LimitOverrunError) as exc:
        raise ProtocolError("frame too large") from exc
    if not raw:
        raise EOFError("connection closed")
    if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
        raise ProtocolError("invalid frame size")
    try:
        value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(
            ProtocolError("non-finite JSON number")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError("invalid JSON") from exc
    if not isinstance(value, dict):
        raise ProtocolError("object expected")
    return value


async def write_json(writer, value):
    data = canonical(value) + b"\n"
    if len(data) > MAX_FRAME:
        raise ProtocolError("frame too large")
    writer.write(data)
    await asyncio.wait_for(writer.drain(), 5)


class Channel:
    def __init__(self, reader, writer, key):
        self.reader, self.writer, self.key = reader, writer, key
        self.sent = self.received = 0

    async def send(self, body):
        self.sent += 1
        envelope = {"seq": self.sent, "body": body}
        await write_json(self.writer, {**envelope, "mac": mac(self.key, envelope)})

    async def receive(self):
        frame = await read_json(self.reader)
        seq, body = frame.get("seq"), frame.get("body")
        if type(seq) is not int or seq != self.received + 1 or not isinstance(body, dict):
            raise ProtocolError("invalid sequence or body")
        expected = mac(self.key, {"seq": seq, "body": body})
        supplied = frame.get("mac")
        if not isinstance(supplied, str) or not hmac.compare_digest(supplied, expected):
            raise ProtocolError("bad frame signature")
        self.received = seq
        return body
