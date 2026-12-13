"""Install authored local builds without replacing other mods or Resource.cfg."""
from pathlib import Path
import re
import shutil
import struct
import tempfile
import uuid

from .build import ROOT
from .paths import WORKSPACE
from third_party.sims3_mcp.dbpf import TYPE_S3SA, TYPE_XML, PackageWriter, fnv64

PROBE = "Sims3Coop.Probe.package"


def probe_bytes():
    # A unique, unreferenced XML resource. No script assembly or game override.
    writer = PackageWriter()
    writer.add(TYPE_XML, 0, fnv64("Sims3Coop.Diagnostics.EmptyProbe"),
               b'<?xml version="1.0" encoding="utf-8"?><base/>')
    return writer.build()


def loads_packages(cfg):
    return bool(re.search(r"^[ \t]*PackedFile[ \t]+Packages[/\\]\*\.package(?:\s|$)",
                          cfg.read_text(encoding="utf-8-sig", errors="replace"), re.I | re.M))


def script_keys(path):
    # Read only the DBPF index: Complete Collection contains multi-GB Store packages.
    with Path(path).open("rb") as stream:
        header = stream.read(96)
        if len(header) != 96 or header[:4] != b"DBPF":
            raise ValueError("Invalid package: " + str(path))
        count, offset = struct.unpack_from("<I", header, 0x24)[0], struct.unpack_from("<I", header, 0x40)[0]
        if count > 1_000_000 or offset < 96:
            raise ValueError("Invalid package index")
        stream.seek(offset)
        data = stream.read(count * 32 + 20)
    if len(data) < 4:
        raise ValueError("Truncated package index: " + str(path))
    flags = struct.unpack_from("<I", data)[0]
    fixed = (flags & 15).bit_count()
    if len(data) < 4 + 4 * fixed + count * (32 - fixed * 4):
        raise ValueError("Truncated package index: " + str(path))
    cursor, constants = 4, []
    for bit in range(4):
        constants.append(struct.unpack_from("<I", data, cursor)[0] if flags & (1 << bit) else None)
        if flags & (1 << bit): cursor += 4
    keys = set()
    for _ in range(count):
        values = []
        for value in constants:
            values.append(struct.unpack_from("<I", data, cursor)[0] if value is None else value)
            if value is None: cursor += 4
        cursor += 16
        if cursor > len(data): raise ValueError("Truncated package index")
        if values[0] == TYPE_S3SA: keys.add((values[0], values[1], (values[2] << 32) | values[3]))
    return keys


def install(mods, *, dist=None, backups=None):
    mods = Path(mods).resolve()
    dist = Path(dist or ROOT / "dist")
    names = ["Sims3Coop.experimental.package", "Sims3Coop.engine-gates.experimental.package"]
    for name in names:
        if not (dist / name).is_file(): raise ValueError("Build both packages first: " + name)
    cfg = mods / "Resource.cfg"
    if (mods / "Packages" / PROBE).exists():
        raise ValueError("Уберите контрольный пакет кнопкой «Сбой игры» → «Отключить кооп».")
    if cfg.exists() and not loads_packages(cfg):
        raise ValueError("Resource.cfg does not load packages directly from Packages")
    keys = set().union(*(script_keys(dist / name) for name in names))
    destinations = {mods / "Packages" / name for name in names}
    for package in mods.rglob("*.package"):
        if package in destinations: continue
        if keys & script_keys(package): raise ValueError("Conflicting script override: " + str(package))
    packages = mods / "Packages"
    packages.mkdir(parents=True, exist_ok=True)
    backup = Path(backups or WORKSPACE / "local/install-backups") / uuid.uuid4().hex
    backup.mkdir(parents=True)
    cache = mods.parent / "scriptCache.package"
    for target in (*destinations, cache):
        if target.exists():
            shutil.copy2(target, backup / target.name)
    # Stage on the destination volume so that replace is atomic even when
    # Documents and LocalAppData live on different drives.
    with tempfile.TemporaryDirectory(dir=mods, prefix=".coop-stage-") as work:
        staged = Path(work)
        changes = [(dist / name, packages / name) for name in names]
        if not cfg.exists():
            changes.append((ROOT / "mod/Resource.cfg", cfg))
        for source, target in changes:
            shutil.copyfile(source, staged / target.name)
        replaced = []
        try:
            for _, target in changes:
                (staged / target.name).replace(target)
                replaced.append(target)
            if (backup / cache.name).is_file():
                cache.unlink()
        except OSError:
            for target in reversed(replaced):
                old = backup / target.name
                if old.is_file():
                    restore = staged / target.name
                    shutil.copy2(old, restore)
                    restore.replace(target)
                else:
                    target.unlink(missing_ok=True)
            raise
    return packages, backup
