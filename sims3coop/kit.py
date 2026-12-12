"""Rebuild the local engine override from the player's own game, offline."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from .build import ROOT, extract_references, make_override
from .install import install
from .paths import FROZEN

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
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        runtime = kit / "runtime.zip"
        if FROZEN or "runtime.zip" in hashes:
            if digest(runtime) != hashes["runtime.zip"]:
                raise ValueError("Повреждена встроенная среда сборки")
            with zipfile.ZipFile(runtime) as archive:
                archive.extractall(stage / "runtime")
            dotnet = stage / "runtime" / "dotnet.exe"
        else:
            dotnet = shutil.which("dotnet")
            if not dotnet:
                raise ValueError("Не найден .NET Runtime x64 версии 6 или новее")
        refs = stage / "refs"
        extract_references(game_bin, refs)
        built = make_override(game_bin, kit / PATCHER[0], refs, stage, stage, dotnet=dotnet)
        if digest(built) != hashes[ENGINE]:
            raise ValueError("Игровые библиотеки отличаются от сборки хоста. Пакеты не установлены.")
        shutil.copyfile(kit / SCRIPT, stage / SCRIPT)
        return install(mods, dist=stage)
