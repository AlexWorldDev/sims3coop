"""Local setup and atomic publication of separate, verified co-op cities."""
import json
import os
from pathlib import Path
import re
import string
import tempfile

from .checkpoints import make_archive, restore_archive, verify_archive
from .cli import check_save, content_hash, inventory, CONTENT_SUFFIXES
from .install import loads_packages, PROBE
from .kit import ENGINE, SCRIPT, digest, install_kit
from .paths import RESOURCES
from .session import make_manifest, tree_hash
from .session_v2 import create_session

VERSION = "1.67.2.024037"
CITY = re.compile(r"(Coop_[0-9a-f]{10,32})(?:_[0-9]{1,3})?\.sims3")
SAVE_EXTENSIONS = {".nhd", ".package", ".data", ".dat", ".bin", ".db", ".sim"}


def find_game(previous=""):
    candidates = [Path(previous)] if previous else []
    if os.name == "nt":
        import winreg
        for key in (r"SOFTWARE\Sims\The Sims 3", r"SOFTWARE\Electronic Arts\Sims\The Sims 3"):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                        candidates.append(Path(winreg.QueryValueEx(k, "Install Dir")[0]) / "Game/Bin")
                except OSError:
                    pass
        import ctypes
        drives = ctypes.windll.kernel32.GetLogicalDrives()
        for index, letter in enumerate(string.ascii_uppercase):
            drive = letter + ":\\"
            if drives & (1 << index) and ctypes.windll.kernel32.GetDriveTypeW(drive) == 3:
                for folder in ("games", "Program Files/EA Games", "Program Files (x86)/Electronic Arts",
                               "Program Files (x86)/Steam/steamapps/common", "SteamLibrary/steamapps/common"):
                    candidates.append(Path(drive) / folder / "The Sims 3/Game/Bin")
    return next((str(p) for p in candidates if (p / "skuversion.txt").is_file() and (p / "TS3W.exe").is_file()), "")


def cities(saves):
    return sorted((p for p in Path(saves).glob("*.sims3") if p.is_dir() and (p / "Meta.data").is_file()),
                  key=lambda p: p.stat().st_mtime_ns, reverse=True)


def check_files(names):
    for name in names:
        if "/" in name or "\\" in name or Path(name).suffix.lower() not in SAVE_EXTENSIONS:
            raise ValueError("В городе есть посторонние файлы. Выберите обычный сейв The Sims 3.")


def publish(archive, saves, sha, name, expected=None, checkpoint=None):
    """Never expose an unverified .sims3 directory or replace existing files."""
    match = CITY.fullmatch(name)
    if not match:
        raise ValueError("Недопустимое имя копии города")
    manifest = verify_archive(archive)
    check_files([r["path"] for r in manifest["files"]])
    if checkpoint and manifest["metadata"].get("id") != checkpoint:
        raise ValueError("Получено другое сохранение")
    saves = Path(saves)
    with tempfile.TemporaryDirectory(dir=saves, prefix=".s3c-") as tmp:
        staged = Path(tmp) / "city"
        restore_archive(archive, staged, sha)
        actual = tree_hash(check_save(staged))
        if expected and actual != expected:
            raise ValueError("Контрольная сумма города не совпала")
        for index in range(1000):
            target = saves / (name if not index else f"{match[1]}_{index}.sims3")
            if os.path.lexists(target):
                if (target.is_dir() and target.resolve() == target.absolute() and any(target.iterdir())
                        and tree_hash(target) == actual):
                    return target
                continue
            staged.rename(target)
            return target
    raise ValueError("Не удалось выбрать свободное имя города")


def create_host_room(data, save, manifest):
    room = Path(data["inventory"]).parent / "room"
    config, _, guest = create_session(manifest, room, allow_shared=True, root_hashes=list(data["groups"].values()))
    data.update(save=str(save), config=str(room / "server.json"), invite=str(room / "host.json"),
                guest=guest, server=config)


def prepare(game, saves, folder, report, closed, source=None, kit=None, *, guest_city=False):
    try:
        import spake2
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise ValueError("Для быстрого старта используйте полный Sims3Coop-Easy.exe.") from exc
    closed()
    game, saves, kit = Path(game).resolve(), Path(saves).resolve(), Path(kit or RESOURCES / "kit")
    if not (game / "skuversion.txt").is_file():
        game = game / "Game/Bin"
    if (game.name.lower() != "bin" or game.parent.name.lower() != "game" or
            not (game / "skuversion.txt").is_file() or
            VERSION not in (game / "skuversion.txt").read_text(encoding="utf-8-sig", errors="replace")):
        raise ValueError("Выберите Game\\Bin для The Sims 3 версии " + VERSION)
    if saves.name.lower() != "saves" or not saves.parent.is_dir():
        raise ValueError("Укажите Saves в профиле The Sims 3. Сначала запустите игру один раз и закройте её.")
    if not (kit / "hashes.json").is_file():
        raise ValueError("Для автоматической установки используйте готовый EXE с комплектом.")
    if source:
        source = Path(source)
        if source.suffix.lower() != ".sims3" or not source.is_dir() or source.resolve() != source.absolute():
            raise ValueError("Выберите папку города .sims3 без ссылок")
        check_save(source)
        check_files([p.name if p.is_file() else "/" for p in source.iterdir()])
    mods = saves.parent / "Mods"
    hashes = json.loads((kit / "hashes.json").read_text(encoding="utf-8"))
    cfg = mods / "Resource.cfg"
    packages = mods / "Packages"
    if (cfg.is_file() and loads_packages(cfg) and not (packages / PROBE).exists() and
            all((packages / n).is_file() and digest(packages / n) == hashes[n] for n in (ENGINE, SCRIPT))):
        report("Оба пакета уже установлены.")
    else:
        report("Устанавливаю мод. Старые пакеты и кэш сохранятся в резервной копии.")
        install_kit(game, mods, kit)
    saves.mkdir(exist_ok=True)
    folder.mkdir(parents=True, exist_ok=False)
    roots = []
    labels = []
    for label, path in (("Игра и DLC", game.parent.parent), ("DCCache", saves.parent / "DCCache"),
                        ("Mods", mods), ("InstalledWorlds", saves.parent / "InstalledWorlds")):
        if path.is_dir() and any(p.is_file() and p.suffix.lower() in CONTENT_SUFFIXES for p in path.rglob("*")):
            report("Проверяю файлы · " + label)
            roots.extend(inventory([path])["roots"])
            labels.append(label)
    data = {"format": 1, "roots": roots}
    (folder / "inventory.json").write_text(json.dumps(data), encoding="utf-8")
    host = not source if guest_city else bool(source)
    result = {"inventory": str(folder / "inventory.json"), "content": content_hash(data), "game": str(game),
              "saves": str(saves), "player": "one" if host else "two", "guest_city": guest_city,
              "groups": dict(zip(labels, (r["sha256"] for r in roots)))}
    if guest_city and not host:
        # A later checkpoint originates on the other PC. Never let the game
        # enumerate it automatically on the computer providing the city.
        backups = folder / "backups"
        backups.mkdir()
        result["backups"] = str(backups)
    if source:
        closed()
        report("Готовлю отдельную копию города…")
        manifest = make_manifest(source, VERSION, result["content"])
        name = source.name if CITY.fullmatch(source.name) and source.parent == saves else "Coop_" + manifest["save_sha256"][:10] + ".sims3"
        archive = folder / "city.zip"
        info = make_archive(source, archive, {"city": name})
        closed()
        save = publish(archive, saves, info["sha256"], name, manifest["save_sha256"])
        result.update(save=str(save), archive=archive, sha=info["sha256"], city_hash=manifest["save_sha256"])
        if host:
            create_host_room(result, save, manifest)
    return result
