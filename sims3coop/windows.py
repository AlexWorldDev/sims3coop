"""Attach only to a selected TS3(W).exe, locate the mod's cooperative mailbox.

Writes are restricted to its inbound slot. No DLL injection, executable patches,
or game offsets. Windows x64 Python is required. GC relocation triggers a rescan.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import struct
import time

from .mailbox import MAGIC, TOTAL, INBOUND, SLOT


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
            raise C.WinError(C.get_last_error())
        self.base = None
        try:
            path, size = C.create_unicode_buffer(32768), W.DWORD(32768)
            if not self.api.QueryFullProcessImageNameW(self.handle, 0, path, C.byref(size)):
                raise C.WinError(C.get_last_error())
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

    def locate(self):
        candidates = []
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
                    self.base = candidate
                    return
            except OSError:
                pass
        self.base = None
        raise OSError("Live co-op mailbox not found. Load a household with the mod installed")

    def _guard(self):
        if self.base is None or self._read_at(self.base, len(MAGIC)) != MAGIC:
            self.base = None
            raise OSError("Game mailbox moved; reconnect to scan again")

    def read(self, offset, length):
        self._guard()
        if offset < 0 or length < 0 or offset + length > TOTAL:
            raise ValueError("Out-of-bounds mailbox read")
        return self._read_at(self.base + offset, length)

    def write(self, offset, data):
        self._guard()
        if offset < INBOUND or offset + len(data) > INBOUND + SLOT:
            raise ValueError("Writes are only allowed in the inbound mailbox")
        done = C.c_size_t()
        buffer = C.create_string_buffer(data)
        if not self.api.WriteProcessMemory(self.handle, self.base + offset, buffer, len(data), C.byref(done)) or done.value != len(data):
            raise OSError("Could not write co-op mailbox")
