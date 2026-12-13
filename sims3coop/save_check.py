"""Offline checks for a native city before it is exposed to the main menu."""
from pathlib import Path
import re
import stat
import struct

from .cli import check_save
from .paths import WORKSPACE
from .session import tree_hash


def _marker(fingerprint):
    if not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("Неверная контрольная сумма города")
    return WORKSPACE / "local" / "blocked-cities" / fingerprint


def blocked(fingerprint):
    return _marker(fingerprint).exists()


def set_blocked(fingerprint, value):
    marker = _marker(fingerprint)
    if value:
        marker.mkdir(parents=True, exist_ok=True)
    elif marker.is_dir():
        marker.rmdir()  # Only an empty marker, never the save.


def require_allowed(fingerprint):
    if blocked(fingerprint):
        raise ValueError(f"Город {fingerprint[:12]} заблокирован на этом ПК. Выберите другой город "
                         "или откройте «Сбой игры» → «Проверить город…».")


def regular_files(folder):
    folder = Path(folder)
    if not folder.is_dir() or folder.resolve() != folder.absolute() or _redirected(folder.lstat()):
        raise ValueError("Выберите обычную папку города без ссылок")
    files = list(folder.iterdir())
    for path in files:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or _redirected(info):
            raise ValueError("В городе есть вложенная папка или ссылка")
    return files


def _redirected(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400


def check_dbpf(path):
    """Check DBPF 2 index and stored extents without decompressing any resource."""
    total = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(96)
        if len(header) < 96 or header[:8] != b"DBPF\x02\0\0\0":
            raise ValueError(f"{path.name} · повреждён или не поддерживается заголовок DBPF")
        count, old_offset, length = struct.unpack_from("<III", header, 0x24)
        offset = struct.unpack_from("<I", header, 0x40)[0] or old_offset
        if not count and path.suffix.lower() == ".package":
            return 0
        if not count or offset < 96 or length < 4 or offset + length > total:
            raise ValueError(f"{path.name} · индекс DBPF пуст или выходит за границы файла")
        stream.seek(offset)
        flags = struct.unpack("<I", stream.read(4))[0]
        if flags & ~15:
            raise ValueError(f"{path.name} · неизвестная разметка индекса DBPF")
        constants = 4 * flags.bit_count()
        stride = 32 - constants
        if 4 + constants + count * stride > length:
            raise ValueError(f"{path.name} · индекс DBPF обрезан")
        stream.seek(constants, 1)
        for i in range(count):
            row = stream.read(stride)
            if len(row) != stride:
                raise ValueError(f"{path.name} · не удалось прочитать индекс DBPF")
            start, size = struct.unpack_from("<II", row, stride - 16)
            size &= 0x7fffffff
            if size and (start < 96 or start + size > total or
                         (start < offset + length and start + size > offset)):
                raise ValueError(f"{path.name} · ресурс №{i+1} вне области данных DBPF")
    return count


def validate_city(folder):
    files = regular_files(folder)
    check_save(folder)
    return sum(check_dbpf(path) for path in files if path.name.lower() == "meta.data" or
               path.suffix.lower() == ".nhd" or (path.suffix.lower() == ".package" and path.stat().st_size))


def inspect_city(folder):
    """Inspect an arbitrary backup in place. Never publish or modify it."""
    folder = Path(folder)
    if not folder.name.lower().endswith((".sims3", ".sims3.backup", ".sims3.bad")):
        raise ValueError("Выберите папку города .sims3 или её резервную копию")
    files = regular_files(folder)
    size = sum(path.stat().st_size for path in files)
    fingerprint = tree_hash(folder, progress=lambda *_: None)
    try:
        count = validate_city(folder)
        result = (f"Проверено записей DBPF · {count}. Ошибок границ индекса не обнаружено.\n"
                  "Загрузку мира и содержимое игровых объектов эта проверка не гарантирует.")
    except ValueError as exc:
        result = "Проверка не пройдена · " + str(exc)
    return fingerprint, (f"Файлов · {len(files)}   Размер · {size / 1048576:.2f} МБ\n"
                         f"SHA-256 · {fingerprint}\n{result}")
