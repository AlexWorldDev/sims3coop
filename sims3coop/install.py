"""Install authored local builds without replacing other mods or Resource.cfg."""
from pathlib import Path
import re
import shutil
import struct
import uuid

from .build import ROOT
from third_party.sims3_mcp.dbpf import TYPE_S3SA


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
    flags = struct.unpack_from("<I", data)[0]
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
    if cfg.exists() and not re.search(r"PackedFile\s+Packages[/\\]\*\.package", cfg.read_text(encoding="utf-8-sig"), re.I):
        raise ValueError("Resource.cfg does not load packages directly from Packages")
    keys = set().union(*(script_keys(dist / name) for name in names))
    destinations = {mods / "Packages" / name for name in names}
    for package in mods.rglob("*.package"):
        if package in destinations: continue
        if keys & script_keys(package): raise ValueError("Conflicting script override: " + str(package))
    packages = mods / "Packages"
    packages.mkdir(parents=True, exist_ok=True)
    backup = Path(backups or ROOT / "local/install-backups") / uuid.uuid4().hex
    backup.mkdir(parents=True)
    for target in destinations:
        if target.exists(): shutil.copy2(target, backup / target.name)
    for name in names:
        target = packages / name
        staged = target.with_suffix(".pending")
        shutil.copyfile(dist / name, staged)
        staged.replace(target)
    if not cfg.exists(): shutil.copyfile(ROOT / "mod/Resource.cfg", cfg)
    cache = mods.parent / "scriptCache.package"
    if cache.exists():
        shutil.copy2(cache, backup / cache.name)
        cache.unlink()
    return packages, backup
