"""Short-lived LAN rendezvous. Discovery carries no code, key or save data."""
import asyncio
import ipaddress
import json
import secrets
import socket
import struct
from contextlib import suppress

from .protocol import canonical

PORT = 37465
QUERY = b"S3C-find-v1:"
ANSWER = b"S3C-here-v1:"
CHUNK = 256 * 1024


def address(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8")):
        raise ValueError("Укажите локальный IPv4 хоста или адрес VPN.")
    return str(ip)


def local_addresses():
    found = set()
    with suppress(OSError):
        for row in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            with suppress(ValueError):
                ip = address(row[4][0])
                if not ip.startswith("127."):
                    found.add(ip)
    return sorted(found, key=lambda ip: (not ip.startswith("192.168."), ip))


class Beacon(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, peer):
        if len(data) == len(QUERY) + 16 and data.startswith(QUERY):
            with suppress(ValueError, OSError):
                address(peer[0])
                self.transport.sendto(ANSWER + data[len(QUERY):], peer)


async def discover(port=PORT, targets=None):
    loop = asyncio.get_running_loop()
    nonce = secrets.token_bytes(16)
    hosts = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        for _ in range(3):
            for dest in targets or ["255.255.255.255"]:
                with suppress(OSError):
                    await loop.sock_sendto(sock, QUERY + nonce, (dest, port))
            try:
                async with asyncio.timeout(0.7):
                    while True:
                        data, peer = await loop.sock_recvfrom(sock, 100)
                        if data == ANSWER + nonce and peer[1] == port:
                            with suppress(ValueError):
                                hosts.add(address(peer[0]))
            except TimeoutError:
                if hosts:
                    break
            except OSError:
                # Windows can report ICMP port-unreachable on the next UDP
                # receive. A different interface or a later inquiry may work.
                await asyncio.sleep(.2)
    if len(hosts) != 1:
        raise ValueError("Найдено комнат: %d. Впишите IP с экрана хоста и повторите." % len(hosts))
    return hosts.pop()


def pin(value):
    code = value.replace(" ", "").replace("-", "")
    if len(code) != 8 or not code.isascii() or not code.isdecimal():
        raise ValueError("Введите восемь цифр с экрана хоста.")
    return code


class Link:
    """One password-authenticated exchange per TCP connection, then AEAD records."""
    def __init__(self, reader, writer, key, host):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.reader, self.writer = reader, writer
        self.cipher = AESGCM(key)
        self.tx, self.rx = (0, 1) if host else (1, 0)

    @classmethod
    async def open(cls, reader, writer, code, host):
        from spake2 import SPAKE2_A, SPAKE2_B
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        exchange = (SPAKE2_A if host else SPAKE2_B)(pin(code).encode("ascii"),
                                                    idA=b"Sims3Coop-host-v1", idB=b"Sims3Coop-guest-v1")
        hello = exchange.start()
        writer.write(hello)
        await writer.drain()
        peer = await asyncio.wait_for(reader.readexactly(len(hello)), 12)
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                   info=b"Sims3Coop/pairing/v1").derive(exchange.finish(peer))
        link = cls(reader, writer, key, host)
        # Both sides must confirm the new key before sending any private data.
        await link.send(b"host" if host else b"guest")
        if await link.read() != (b"guest" if host else b"host"):
            raise ValueError("Неверный код комнаты.")
        return link

    async def send(self, data):
        if not 0 < len(data) <= CHUNK:
            raise ValueError("Недопустимый размер сообщения")
        encrypted = self.cipher.encrypt(self.tx.to_bytes(12, "big"), data, None)
        self.tx += 2
        self.writer.write(struct.pack("!I", len(encrypted)) + encrypted)
        await asyncio.wait_for(self.writer.drain(), 60)

    async def read(self, timeout=60):
        async with asyncio.timeout(timeout):
            size, = struct.unpack("!I", await self.reader.readexactly(4))
            if not 16 < size <= CHUNK + 16:
                raise ValueError("Недопустимый размер сообщения")
            data = self.cipher.decrypt(self.rx.to_bytes(12, "big"), await self.reader.readexactly(size), None)
            self.rx += 2
            return data

    async def tell(self, **data):
        await self.send(canonical(data))

    async def message(self, timeout=60):
        data = json.loads(await self.read(timeout))
        if not isinstance(data, dict):
            raise ValueError("Неверный ответ лаунчера")
        return data

    async def close(self):
        self.writer.close()
        with suppress(OSError, TimeoutError):
            await asyncio.wait_for(self.writer.wait_closed(), 2)
