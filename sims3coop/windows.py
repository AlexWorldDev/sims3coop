"""Attach only to a selected TS3(W).exe, locate the mod's cooperative mailbox.

Writes are restricted to its inbound slot and verified inbound frame array. No DLL injection, executable patches,
or game offsets. Windows x64 Python is required. GC relocation triggers a rescan.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import logging
import struct
import time

from .mailbox import MAGIC, TOTAL, INBOUND, SLOT
from . import bulk


def game_access_error(pid, error):
    """Keep process permission failures distinct from denied file access."""
    if getattr(error, "winerror", None) != 5:
        return error
    return PermissionError(
        f"Windows отказала в доступе к процессу игры (PID {pid}, WinError 5). "
        "Проверьте, что игра и Sims3Coop запущены от одного пользователя без прав администратора. "
        "Если Sims3Launcher требует повышения прав, попробуйте открыть Game\\Bin\\TS3W.exe напрямую. "
        "Сервер можно оставить запущенным.")


class MEMORY_BASIC_INFORMATION(C.Structure):
    _fields_ = [("BaseAddress", C.c_void_p), ("AllocationBase", C.c_void_p),
                ("AllocationProtect", W.DWORD), ("PartitionId", W.WORD),
                ("RegionSize", C.c_size_t), ("State", W.DWORD),
                ("Protect", W.DWORD), ("Type", W.DWORD)]


class GameMemory:
    def __init__(self, pid):
        if os.name != "nt" or C.sizeof(C.c_void_p) != 8:
            raise OSError("Requires 64-bit Python on Windows")
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        self.api.OpenProcess.restype = W.HANDLE
        self.api.CloseHandle.argtypes = [W.HANDLE]
        self.api.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
        self.api.VirtualQueryEx.argtypes = [W.HANDLE, C.c_void_p, C.POINTER(MEMORY_BASIC_INFORMATION), C.c_size_t]
        self.api.VirtualQueryEx.restype = C.c_size_t
        for name in ("ReadProcessMemory", "WriteProcessMemory"):
            method = getattr(self.api, name)
            method.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]
            method.restype = W.BOOL
        self.handle = self.api.OpenProcess(0x0400 | 0x0010 | 0x0020 | 0x0008, False, pid)
        if not self.handle:
            raise game_access_error(pid, C.WinError(C.get_last_error()))
        self.base = None
        self.bulk_bases = {}
        self.epoch = None
        self.last_recovery = float("-inf")
        try:
            path, size = C.create_unicode_buffer(32768), W.DWORD(32768)
            if not self.api.QueryFullProcessImageNameW(self.handle, 0, path, C.byref(size)):
                raise game_access_error(pid, C.WinError(C.get_last_error()))
            if os.path.basename(path.value).lower() not in ("ts3w.exe", "ts3.exe"):
                raise ValueError("The selected process is not TS3W.exe / TS3.exe")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None

    def _read_at(self, address, length):
        buffer, done = C.create_string_buffer(length), C.c_size_t()
        if not self.api.ReadProcessMemory(self.handle, address, buffer, length, C.byref(done)) or done.value != length:
            raise OSError("Could not read game memory; the game may have closed")
        return buffer.raw

    def report_space(self, stage):
        # Query region sizes only, without copying memory or logging addresses.
        cursor, free, largest, slots, blocks = 0x10000, 0, 0, 0, 0
        while cursor < 2**32:
            info = MEMORY_BASIC_INFORMATION()
            if not self.api.VirtualQueryEx(self.handle, cursor, C.byref(info), C.sizeof(info)):
                break
            end = min(2**32, int(info.BaseAddress or cursor) + info.RegionSize)
            if end <= cursor:
                break
            if info.State == 0x10000:
                free += end - cursor
                largest = max(largest, end - cursor)
                slots += (end - cursor) // bulk.TOTAL
                blocks += (end - cursor) // (bulk.BLOCK + 65536)
            cursor = end
        if cursor >= 0x80000000:
            logging.getLogger("sims3coop").info(
                "TS3W · %s · свободно адресного пространства %d МБ · крупнейший блок %d КБ",
                stage, free // 1048576, largest // 1024)
            self.prefer_pages = slots < 2
            self.allow_blocks = blocks >= 2 * bulk.COUNT

    def acknowledged(self, sequence):
        return struct.unpack("<I", self.read(44, 4))[0] == sequence

    def locate(self):
        candidates = []
        frames = []
        self.bulk_bases = {}
        address = 0x10000
        # The supported retail game is 32 bit. Include executable heap pages used by Mono.
        while address < 0x100000000:
            info = MEMORY_BASIC_INFORMATION()
            if not self.api.VirtualQueryEx(self.handle, address, C.byref(info), C.sizeof(info)):
                break
            start, end = int(info.BaseAddress or address), int(info.BaseAddress or address) + info.RegionSize
            if end <= address:
                break
            if info.State == 0x1000 and not info.Protect & (0x100 | 0x01) and info.Protect & 0xFF in (0x04, 0x08, 0x40, 0x80):
                cursor = start
                while cursor < end:
                    length = min(1024 * 1024, end - cursor)
                    try:
                        blob = self._read_at(cursor, length)
                        hit = blob.find(MAGIC)
                        while hit >= 0:
                            candidate = cursor + hit
                            try:
                                header = self._read_at(candidate, 64)
                                if struct.unpack_from("<II", header, 32) == (1, TOTAL):
                                    candidates.append((candidate, header[40:56]))
                            except OSError:
                                pass
                            hit = blob.find(MAGIC, hit + 1)
                        for kind, marker in (("export", bulk.EXPORT_MAGIC), ("import", bulk.IMPORT_MAGIC)):
                            hit = blob.find(marker)
                            while hit >= 0:
                                candidate = cursor + hit
                                try:
                                    header = self._read_at(candidate, bulk.HEADER)
                                    if header[:32] == marker and struct.unpack_from("<II", header, 32) in ((1, bulk.CAPACITY), (2, bulk.CAPACITY)):
                                        frames.append((kind, candidate, header))
                                except OSError:
                                    pass
                                hit = blob.find(marker, hit + 1)
                    except OSError:
                        pass
                    # Preserve marker matches straddling a chunk boundary.
                    cursor += max(1, length - 63) if cursor + length < end else length
            address = end
        # Managed arrays can move. Only select a live candidate whose heartbeat advances.
        time.sleep(0.65)
        for candidate, heartbeat in candidates:
            try:
                header = self._read_at(candidate, 64)
                if header.startswith(MAGIC) and header[40:56] != heartbeat:
                    epoch = struct.unpack_from("<q", header, 48)[0]
                    if self.epoch is not None and epoch != self.epoch:
                        continue
                    self.epoch = epoch
                    self.base = candidate
                    blocks = {"export": {}, "import": {}}
                    duplicate = False
                    for kind, address, old in frames:
                        try:
                            current = self._read_at(address, bulk.HEADER)
                            marker = bulk.EXPORT_MAGIC if kind == "export" else bulk.IMPORT_MAGIC
                            if old[56:60] == current[56:60] or old[:40] != current[:40] or old[48:56] != current[48:56]:
                                continue
                            index = struct.unpack_from("<I", current, 60)[0]
                            if bulk.block_matches(current, marker, epoch, index) and old[60:] == current[60:]:
                                if blocks[kind].setdefault(index, address) != address:
                                    duplicate = True
                            elif bulk.header_matches(current, marker, epoch):
                                self.bulk_bases[kind] = address
                        except OSError:
                            pass
                    if not duplicate and all(len(group) == bulk.COUNT for group in blocks.values()):
                        self.bulk_bases = {kind: tuple(group[i] for i in range(bulk.COUNT))
                                           for kind, group in blocks.items()}
                    return
            except OSError:
                pass
        self.base = None
        raise OSError("Live co-op mailbox not found. Load a household with the mod installed")

    def _guard(self):
        if self.base is not None:
            try:
                header = self._read_at(self.base, 56)
                if (header.startswith(MAGIC) and struct.unpack_from("<II", header, 32) == (1, TOTAL)
                        and struct.unpack_from("<q", header, 48)[0] == self.epoch):
                    return
            except OSError:
                pass
        self._recover()

    def refresh_stalled(self):
        # A long game task can also suspend the heartbeat. Keep the current
        # channel if no replacement is proven live in the same world.
        original, frames = self.base, self.bulk_bases
        try:
            self.locate()
        except OSError:
            self.base, self.bulk_bases = original, frames
            return False
        return self.base != original

    def _recover(self):
        self.base = None
        if self.epoch is None or time.monotonic() - self.last_recovery < 5:
            raise OSError("Канал игры недоступен. Поставьте игру на паузу и подключитесь заново.")
        self.locate()
        self.last_recovery = time.monotonic()

    def read(self, offset, length):
        self._guard()
        if offset < 0 or length < 0 or offset + length > TOTAL:
            raise ValueError("Out-of-bounds mailbox read")
        return self._read_at(self.base + offset, length)

    def write(self, offset, data):
        self._guard()
        if offset < INBOUND or offset + len(data) > INBOUND + SLOT:
            raise ValueError("Writes are only allowed in the inbound mailbox")
        self._write_at(self.base + offset, data)

    def _write_at(self, address, data):
        done = C.c_size_t()
        buffer = C.create_string_buffer(data)
        if not self.api.WriteProcessMemory(self.handle, address, buffer, len(data), C.byref(done)) or done.value != len(data):
            raise OSError("Could not write co-op mailbox")

    @property
    def supports_bulk(self):
        return set(self.bulk_bases) == {"export", "import"}

    def read_bulk(self, epoch, sequence):
        return bulk.read_frame(_BulkRegion(self, "export", epoch), bulk.EXPORT_MAGIC, epoch, sequence)

    def write_bulk(self, epoch, text):
        return bulk.write_frame(_BulkRegion(self, "import", epoch), epoch, text)


class _BulkRegion:
    def __init__(self, owner, kind, epoch):
        self.owner, self.kind, self.epoch = owner, kind, epoch
        self.segmented = None

    def guard(self, index=0):
        self.owner._guard()
        address = self.owner.bulk_bases.get(self.kind)
        marker = bulk.EXPORT_MAGIC if self.kind == "export" else bulk.IMPORT_MAGIC
        for attempt in range(2):
            try:
                if address is not None:
                    segmented = isinstance(address, tuple)
                    if self.segmented is None:
                        self.segmented = segmented
                    elif self.segmented != segmented:
                        break
                if isinstance(address, tuple):
                    part = address[index]
                    if bulk.block_matches(self.owner._read_at(part, bulk.HEADER), marker, self.epoch, index):
                        return part
                elif address is not None and bulk.header_matches(self.owner._read_at(address, bulk.HEADER), marker, self.epoch):
                    return address
            except OSError:
                pass
            if not attempt:
                self.owner._recover()
                address = self.owner.bulk_bases.get(self.kind)
        raise OSError("Канал кадров недоступен. Подключитесь заново.")

    def read(self, offset, length):
        if offset < 0 or length < 0 or offset + length > bulk.TOTAL:
            raise ValueError("Out-of-bounds bulk read")
        base = self.guard()
        if isinstance(self.owner.bulk_bases[self.kind], tuple):
            if offset == 0 and length == bulk.HEADER:
                header = self.owner._read_at(base, length)
                marker = bulk.EXPORT_MAGIC if self.kind == "export" else bulk.IMPORT_MAGIC
                if not bulk.block_matches(header, marker, self.epoch, 0):
                    raise OSError("Block header changed")
                return header[:32] + struct.pack("<I", 1) + header[36:]
            return b"".join(self.owner._read_at(self.guard(i) + start, n)
                            for i, start, n in bulk.block_ranges(offset - bulk.HEADER, length))
        return self.owner._read_at(base + offset, length)

    def write(self, offset, data):
        if self.kind != "import" or not ((40 <= offset and offset + len(data) <= 48) or
                                          (bulk.HEADER <= offset and offset + len(data) <= bulk.TOTAL)):
            raise ValueError("Writes are only allowed in the inbound frame payload and sequence lock")
        base = self.guard()
        if offset >= bulk.HEADER and isinstance(self.owner.bulk_bases[self.kind], tuple):
            pos = 0
            for i, start, n in bulk.block_ranges(offset - bulk.HEADER, len(data)):
                self.owner._write_at(self.guard(i) + start, data[pos:pos+n])
                pos += n
            return
        self.owner._write_at(base + offset, data)
