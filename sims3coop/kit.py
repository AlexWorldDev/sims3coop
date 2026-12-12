"""Rebuild the local engine override from the player's own game, offline."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from .build import ROOT, extract_references, make_override
from .install import install

SCRIPT = "Sims3Coop.experimental.package"
ENGINE = "Sims3Coop.engine-gates.experimental.package"
PATCHER = ("EnginePatcher.dll", "EnginePatcher.deps.json", "EnginePatcher.runtimeconfig.json", "Mono.Cecil.dll")


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install_kit(game_bin, mods, kit=None):
    kit = Path(kit or ROOT / "kit")
    hashes = json.loads((kit / "hashes.json").read_text(encoding="utf-8"))
    for name in (*PATCHER, SCRIPT):
        if digest(kit / name) != hashes[name]:
            raise ValueError("Повреждён файл комплекта " + name)
    if not shutil.which("dotnet"):
        raise ValueError("Не найден .NET Runtime x64 версии 6 или новее")
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        refs = stage / "refs"
        extract_references(game_bin, refs)
        built = make_override(game_bin, kit / PATCHER[0], refs, stage, stage)
        if digest(built) != hashes[ENGINE]:
            raise ValueError("Игровые библиотеки отличаются от сборки хоста. Пакеты не установлены.")
        shutil.copyfile(kit / SCRIPT, stage / SCRIPT)
        return install(mods, dist=stage)
