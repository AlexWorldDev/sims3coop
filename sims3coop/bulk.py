"""Bounded frame arrays owned by the mod; sequence locks reject torn copies."""
import struct

EXPORT_MAGIC = b"S3COOP_OUT_730F134B9C2D4B359181A"
IMPORT_MAGIC = b"S3COOP_IN__730F134B9C2D4B359181A"
HEADER = 64
CAPACITY = 8 * 1024**2
TOTAL = HEADER + CAPACITY
BLOCK = 65536
COUNT = CAPACITY // BLOCK


def block_matches(header, magic, epoch, index):
    return (len(header) == HEADER and header[:32] == magic and 0 <= index < COUNT and
            struct.unpack_from("<II", header, 32) == (2, CAPACITY) and
            struct.unpack_from("<q", header, 48)[0] == int(epoch) and
            struct.unpack_from("<I", header, 60)[0] == index)


def block_ranges(offset, size):
    if offset < 0 or size < 0 or offset + size > CAPACITY:
        raise ValueError("Invalid block range")
    while size:
        index, start = divmod(offset, BLOCK)
        amount = min(size, BLOCK - start)
        yield index, HEADER + start, amount
        offset += amount
        size -= amount


def header_matches(header, magic, epoch):
    return (len(header) == HEADER and header[:32] == magic and
            struct.unpack_from("<II", header, 32) == (1, CAPACITY) and
            struct.unpack_from("<q", header, 48)[0] == int(epoch))


def read_frame(memory, magic, epoch, sequence):
    before = memory.read(0, HEADER)
    if not header_matches(before, magic, epoch):
        raise OSError("Bulk frame belongs to a different or relocated world")
    seq, length = struct.unpack_from("<II", before, 40)
    if not seq or seq & 1 or seq != sequence or length > CAPACITY:
        raise ValueError("Incomplete or unexpected bulk frame")
    data = memory.read(HEADER, length)
    after = memory.read(0, HEADER)
    # The simulation heartbeat at byte 56 may advance during a read.
    if after[:56] != before[:56]:
        raise ValueError("Bulk frame changed during read")
    return data.decode("utf-8", errors="strict")


def write_frame(memory, epoch, text):
    data = text.encode("utf-8")
    if len(data) > CAPACITY:
        raise ValueError("Bulk frame exceeds capacity")
    header = memory.read(0, HEADER)
    if not header_matches(header, IMPORT_MAGIC, epoch):
        raise OSError("Bulk input belongs to a different or relocated world")
    old = struct.unpack_from("<I", header, 40)[0]
    seq = ((old | 1) + 1) & 0xFFFFFFFF or 2
    memory.write(40, struct.pack("<I", seq - 1))
    memory.write(44, struct.pack("<I", len(data)))
    memory.write(HEADER, data)
    memory.write(40, struct.pack("<I", seq))
    return seq
