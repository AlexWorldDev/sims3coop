"""Reversible, offline isolation of startup crashes in the selected TS3 profile."""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import tempfile

from .kit import ENGINE, SCRIPT, digest
from .install import PROBE, loads_packages, probe_bytes
from .paths import RESOURCES
from .quick_setup import CITY


def profile_for(saves):
    saves = Path(saves).absolute()
    profile = saves.parent.resolve()
    if saves.name.lower() != "saves" or not any(
            (profile / item).is_file() for item in
            ("Options.ini", "DeviceConfig.log", "Mods/Packages/" + SCRIPT, "Mods/Packages/" + ENGINE)):
        raise ValueError("Проверьте поле Saves. Рядом должны быть Options.ini, DeviceConfig.log или пакеты коопа.")
    return profile


def _backup(profile):
    # Stay on the same volume for renames. Never put backups under Mods or Saves.
    return Path(tempfile.mkdtemp(prefix="Sims3Coop-backup-", dir=profile))


def relocate_city(saves, selected, *, restore=False):
    """Move exactly one launcher-named city between Saves and a sibling folder."""
    profile = profile_for(saves)
    live, hidden = profile / "Saves", profile / "Sims3Coop-Hidden"
    source, dest = (hidden, live) if restore else (live, hidden)
    selected = Path(selected).absolute()
    if (selected.parent != source or not CITY.fullmatch(selected.name) or not selected.is_dir()
            or selected.is_symlink() or selected.resolve() != selected or dest.resolve() != dest):
        raise ValueError("Выберите только папку Coop_… .sims3 из указанного каталога. Ссылки не поддерживаются.")
    target = dest / selected.name
    if target.exists() or target.is_symlink():
        raise ValueError("Такая копия уже есть в папке назначения. Перезапись запрещена.")
    dest.mkdir(exist_ok=True)
    selected.rename(target)
    return target


def install_probe(saves):
    profile = profile_for(saves)
    mods = profile / "Mods"
    packages = mods / "Packages"
    cfg = mods / "Resource.cfg"
    if not packages.is_dir() or packages.resolve() != packages or not cfg.is_file() or not loads_packages(cfg):
        raise ValueError("Проверьте Mods, Resource.cfg и папку Packages.")
    if any(p.is_file() for p in mods.rglob("*.package")):
        raise ValueError("Контрольный тест требует пустой папки Mods без других .package. Оставьте Resource.cfg.")
    target = packages / PROBE
    with target.open("xb") as stream:
        stream.write(probe_bytes())


def disable_coop(saves):
    profile = profile_for(saves)
    packages = profile / "Mods/Packages"
    targets = [packages / name for name in (SCRIPT, ENGINE, PROBE) if (packages / name).is_file()]
    if not targets:
        raise ValueError("В Mods\\Packages нет штатных пакетов коопа. Проверьте путь Saves и отчёт.")
    cache = profile / "scriptCache.package"
    if cache.is_file() and any(p.name != PROBE for p in targets):
        targets.append(cache)
    return _isolate(profile, targets)


def script_only(saves):
    """Offline loading test with exactly one bundled script and a fresh cache."""
    profile = profile_for(saves)
    mods = profile / "Mods"
    packages = mods / "Packages"
    cfg = mods / "Resource.cfg"
    if (not packages.is_dir() or packages.resolve() != packages or not cfg.is_file()
            or not loads_packages(cfg)):
        raise ValueError("Для теста нужен настроенный каталог Mods/Packages и Resource.cfg.")
    if any(p not in (packages / ENGINE, packages / SCRIPT) for p in mods.rglob("*.package")):
        raise ValueError("Для отдельной проверки уберите сторонние и контрольные пакеты из Mods.")
    kit = RESOURCES / "kit"
    source = kit / SCRIPT
    expected = json.loads(_header(kit / "hashes.json"))[SCRIPT]
    if digest(source) != expected:
        raise ValueError("Не совпадает контрольная сумма скрипта в комплекте")
    cache = profile / "scriptCache.package"
    destination = packages / SCRIPT
    targets = [p for p in (packages / ENGINE, destination, cache) if p.is_file()]
    with tempfile.TemporaryDirectory(dir=mods) as tmp:
        staged = Path(tmp) / "script.tmp"
        shutil.copyfile(source, staged)
        if digest(staged) != expected:
            raise ValueError("Ошибка копирования скрипта")
        return _isolate(profile, targets, staged, destination)


def _isolate(profile, targets, staged=None, destination=None):
    for path in targets:
        if path.resolve() != path or path.is_symlink():
            raise ValueError("Обнаружена ссылка. Перенесите пакеты вручную после проверки пути.")
    backup = _backup(profile)
    moved = []
    try:
        for path in targets:
            path.rename(backup / path.name)
            moved.append(path)
        if staged:
            staged.rename(destination)
    except OSError as error:
        for path in reversed(moved):
            try:
                if not path.exists():
                    (backup / path.name).rename(path)
            except OSError:
                pass  # The original is still safe in backup.
        raise OSError(f"Не удалось отключить комплект. Проверьте папку {backup}. {error}") from error
    return backup


def set_windowed(saves):
    profile = profile_for(saves)
    path = profile / "Options.ini"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("Для оконного режима нужен обычный файл Options.ini в папке игры в Документах.")
    raw = path.read_bytes()
    # Preserve the player's byte encoding, BOM, unrelated options and line endings.
    pattern = rb"(?im)^(?:\xef\xbb\xbf)?[ \t]*fullscreen[ \t]*=[ \t]*([01])[ \t]*\r?$"
    matches = list(re.finditer(pattern, raw))
    if len(matches) != 1:
        raise ValueError("В Options.ini нужна одна строка fullscreen = 1 или fullscreen = 0.")
    pos = matches[0].start(1)
    if raw[pos] == ord("0"):
        raise ValueError("Оконный режим уже включён.")
    backup = _backup(profile)
    shutil.copy2(path, backup / path.name)
    new = backup / "windowed.tmp"
    new.write_bytes(raw[:pos] + b"0" + raw[pos + 1:])
    if path.read_bytes() != raw or (backup / path.name).read_bytes() != raw:
        raise ValueError("Options.ini изменился во время проверки. Закройте игру и повторите.")
    new.replace(path)
    return backup


def _header(path):
    if not path.is_file() or path.is_symlink():
        return ""
    with path.open("rb") as stream:
        data = stream.read(65536)
    return data.decode("utf-8-sig", errors="replace")


def latest_crash(profile):
    found = []
    for path in profile.glob("xcpt*.txt"):
        try:
            if path.is_file() and not path.is_symlink():
                found.append((path.stat().st_mtime_ns, path))
        except FileNotFoundError:
            continue
    return max(found, default=None)


class LaunchTrace:
    """Session-local baseline. No command lines, dump files or process access."""
    def __init__(self, saves):
        self.profile = profile_for(saves)
        self.started = datetime.now()
        self.before = latest_crash(self.profile)
        self.exit_code = None


def report(saves, game_bin=None, trace=None):
    """Only allowlisted fields, never log filenames, raw lines, paths or dumps."""
    profile = profile_for(saves)
    lines = ["Sims3Coop 0.5 | Диагностика запуска", "Файлы на момент проверки"]
    hashes = RESOURCES / "kit/hashes.json"
    expected = json.loads(_header(hashes)) if hashes.is_file() else {}
    mods = profile / "Mods"
    cfg = mods / "Resource.cfg"
    lines.append("Resource.cfg Packages/*.package — " + ("да" if cfg.is_file() and loads_packages(cfg) else "нет"))
    if (mods / "Packages" / PROBE).is_file():
        lines.append("Контрольный пакет установлен")
    for name in (SCRIPT, ENGINE):
        path = mods / "Packages" / name
        state = "нет"
        if path.is_file():
            state = "есть"
            if name in expected:
                state = "совпадает с EXE" if digest(path) == expected[name] else "отличается от EXE"
        lines.append(f"{name} — {state}")
    other = [p for p in mods.rglob("*.package") if p.is_file() and
             p not in (mods / "Packages" / SCRIPT, mods / "Packages" / ENGINE, mods / "Packages" / PROBE)]
    lines.append(f"Других пакетов в Mods — {len(other)}, из них с именем Sims3Coop — "
                 f"{sum(p.name.lower().startswith('sims3coop') for p in other)}")
    lines.append("scriptCache.package — " + ("есть" if (profile / "scriptCache.package").is_file() else "нет"))

    def field(text, label, pattern):
        match = re.search(pattern, text, re.I | re.M)
        if match:
            lines.append(label + " — " + match.group(1).strip())

    if game_bin:
        folder = Path(game_bin)
        field(_header(folder / "skuversion.txt"), "GameVersion", r"^GameVersion\s*=\s*([\d.]+)")
        if not (folder / "TS3W.exe").is_file():
            lines.append("TS3W.exe не найден. Проверьте путь Game\\Bin и версию игры.")
        for name in ("scripts.package", "simcore.package", "gameplay.package"):
            path = folder / name
            if not path.is_file():
                lines.append("В Game\\Bin отсутствует " + name)
            else:
                with path.open("rb") as stream:
                    if stream.read(4) != b"DBPF":
                        lines.append("Неверный заголовок " + name)
        extra = [name for name in ("d3d9.dll", "dxgi.dll", "dinput8.dll", "ddraw.dll",
                                   "TS3Patch.asi") if (folder / name).is_file()]
        if extra:
            lines.append("Game\\Bin — " + ", ".join(extra))
        for name in ("TS3W.exe", "ddraw.dll", "TS3Patch.asi", "TS3Patch.txt",
                     "GraphicsCards.sgr", "GraphicsRules.sgr"):
            path = folder / name
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 64 * 1024**2:
                lines.append(name + " SHA256/12 — " + digest(path)[:12])
    options = _header(profile / "Options.ini")
    for key in ("fullscreen", "resolution", "advancedrendering", "edgesmoothing"):
        field(options, key, rf"^[ \t]*{key}[ \t]*=[ \t]*([0-9][0-9 \t]*)")
    device = _header(profile / "DeviceConfig.log")
    if not device:
        lines.append("DeviceConfig.log отсутствует или пуст")
    for label in ("Name (driver)", "Name (database)", "Driver version", "Texture memory", "Memory"):
        field(device, label, rf"^[ \t]*{re.escape(label)}:[ \t]*([a-z0-9 ._\-+(),\[\]:<>]{{1,120}})\r?$")
    latest = latest_crash(profile)
    if trace and trace.profile == profile:
        lines.append("Запуск из лаунчера — " + trace.started.strftime("%Y-%m-%d %H:%M:%S"))
        if trace.exit_code is not None:
            lines.append(f"Код выхода TS3W.exe — 0x{trace.exit_code & 0xffffffff:08X}")
        if latest == trace.before:
            lines.append("Нового xcpt после запуска нет. Старые отчёты исключены.")
            return "\n".join(lines)
        if latest:
            lines.append("После запуска появился или обновился xcpt")
    elif latest:
        lines.append("Последний записанный сбой может относиться к другому запуску")
    if latest:
        stamp, crash = latest
        lines.append("Последний xcpt — " + datetime.fromtimestamp(stamp / 1e9).strftime("%Y-%m-%d %H:%M:%S"))
        text = _header(crash)
        for key in ("Available physical memory", "Free virtual memory", "Total virtual memory"):
            field(text, key, rf"^{key}:[ \t]*(\d+ *Mb)")
        field(text, "Ошибка", r"^type:[ \t]*(0x[0-9a-f]+|[a-z][a-z0-9_]{2,47})\b")
        field(text, "Адрес в модуле", r'^address:[^"\r\n]*"[^"\r\n]+":(0x[0-9a-f]+:0x[0-9a-f]+)')
        field(text, "Модуль", r'^address:[^"\r\n]*"(?:[^"\r\n]*[\\/])?([a-z0-9_.-]+\.(?:dll|exe))"')
    else:
        lines.append("Отчётов xcpt*.txt нет")
    return "\n".join(lines)
