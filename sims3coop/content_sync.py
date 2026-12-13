"""Detailed inventory and explicitly approved, reversible changes over the paired link."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile

from .checkpoints import safe_name
from .cli import CONTENT_SUFFIXES, content_hash
from .kit import ENGINE, SCRIPT, digest
from .pairing import CHUNK
from .protocol import canonical
from .session import tree_hash

LABELS = ("Игра и DLC", "DCCache", "Mods", "InstalledWorlds")
ACTIONS = {"to_guest": "Копировать с хоста гостю", "to_host": "Копировать от гостя хосту",
           "drop_host": "Убрать у хоста", "drop_guest": "Убрать у гостя"}
MAX_ITEMS = 100000
MAX_BATCH = 500
TIMEOUT = 1800


def roots(data):
    profile = Path(data["saves"]).parent
    return dict(zip(LABELS, [Path(data["game"]).parent.parent, *(profile / k for k in LABELS[1:])]))


def scan(data, report):
    index, groups, items = {}, {}, []
    ui = data.get("review")
    if ui:
        ui.show("reset")
    for label, root in roots(data).items():
        if not root.is_dir() or not any(p.is_file() and p.suffix.lower() in CONTENT_SUFFIXES for p in root.rglob("*")):
            continue
        report("Проверяю файлы · " + label)

        def progress(name, size, sha):
            if sha is not None:
                key = (label, name.lower())
                if key in index:
                    raise ValueError("Повторяющееся имя в описи: " + name)
                index[key] = (name, size, sha)
            if ui:
                ui.show("file", label, name, size, sha)

        groups[label] = tree_hash(root, CONTENT_SUFFIXES, progress=progress)
        items.append({"path": str(root.resolve()), "sha256": groups[label]})
    inv = {"format": 1, "roots": items}
    path = Path(data["inventory"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(inv), encoding="utf-8")
    tmp.replace(path)
    data.update(content=content_hash(inv), groups=groups, index=index)
    if ui:
        ui.show("scanned", len(index))


def differences(host, guest):
    # Both peers must derive the same displayed order and numbered choices.
    return [(label, host.get((label, key)), guest.get((label, key)))
            for label, key in sorted(host.keys() | guest.keys())
            if (host.get((label, key)) or (None,))[1:] != (guest.get((label, key)) or (None,))[1:]]


def validate_name(label, name):
    if label not in LABELS or not isinstance(name, str) or len(name) > 1024:
        raise ValueError("Недопустимый путь описи")
    relative = safe_name(name)
    if relative.suffix.lower() not in CONTENT_SUFFIXES or any(c in name for c in '<>"|?*'):
        raise ValueError("Файл вне описи игры")
    for part in relative.parts:
        if part.startswith(".") or "~" in part and re.search(r"~\d", part):
            raise ValueError("Скрытый путь или короткое имя файла")
    return relative


def checked_path(data, label, name):
    relative = validate_name(label, name)
    root = roots(data)[label]
    path = root.joinpath(*relative.parts)
    if not root.is_absolute() or path.resolve() != path or root == Path(root.anchor):
        raise ValueError("Недопустимый корень или перенаправление пути")
    for entry in (path, *path.parents):
        if os.path.lexists(entry):
            st = entry.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError("Ссылки и точки перенаправления не поддерживаются")
            if entry == path and (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1):
                raise ValueError("Ожидался обычный файл без дополнительных ссылок")
        if entry == root:
            break
    if path.name.lower() in (ENGINE.lower(), SCRIPT.lower()):
        raise ValueError("Пакеты Sims3Coop обновляются кнопкой установки из одного EXE на обоих ПК.")
    for forbidden in (Path(data["saves"]), Path(data["inventory"]).parent):
        if path.is_relative_to(forbidden):
            raise ValueError("Файл относится к сохранениям или данным комнаты")
    return path


def validate_plan(rows, action, selected):
    if (action not in ACTIONS or not isinstance(selected, list) or not 1 <= len(selected) <= MAX_BATCH
            or any(type(i) is not int or not 0 <= i < len(rows) for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError(f"Выберите от 1 до {MAX_BATCH} различных файлов.")
    for i in selected:
        label, host, guest = rows[i]
        required = host if action in ("to_guest", "drop_host") else guest
        if not required:
            raise ValueError("На выбранной стороне нет файла " + (host or guest)[0])
        validate_name(label, required[0])
        if Path(required[0]).name.lower() in (ENGINE.lower(), SCRIPT.lower()):
            raise ValueError("Обновите пакеты Sims3Coop установкой одинаковой версии лаунчера.")


def ensure_current(path, recorded):
    if recorded is None:
        if os.path.lexists(path):
            raise ValueError("После описи появился файл " + str(path))
    elif not path.is_file() or path.stat().st_size != recorded[1] or digest(path) != recorded[2]:
        raise ValueError("После описи файл изменился. Повторите проверку · " + str(path))


def backup_file(data, batch, label, path, existing):
    if not existing:
        return
    target = batch / label / existing[0]
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.resolve() != target or not target.is_relative_to(Path(data["inventory"]).parent):
        raise ValueError("Некорректный путь резервной копии")
    with path.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst, CHUNK)
        dst.flush()
        os.fsync(dst.fileno())
    ensure_current(target, existing)


async def receive_file(link, data, batch, label, local, source, closed):
    name = (local or source)[0]
    path = checked_path(data, label, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if source[1] > shutil.disk_usage(path.parent).free:
        raise ValueError("Недостаточно места для получения файла " + name)
    stage = None
    try:
        # Keep partially received data outside the game file extension list.
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".s3c-", suffix=".tmp", delete=False) as output:
            stage = Path(output.name)
            remaining = source[1]
            checksum = hashlib.sha256()
            while remaining:
                chunk = await link.read()
                if not chunk:
                    raise EOFError("Передача прервана · " + name)
                if len(chunk) > remaining:
                    raise ValueError("Размер файла превышает опись")
                output.write(chunk)
                checksum.update(chunk)
                remaining -= len(chunk)
            output.flush()
            os.fsync(output.fileno())
        if checksum.hexdigest() != source[2]:
            raise ValueError("Не совпадает SHA-256 файла " + name)
        checked_path(data, label, name)
        ensure_current(path, local)
        backup_file(data, batch, label, path, local)
        closed()
        checked_path(data, label, name)
        ensure_current(path, local)
        if local:
            stage.replace(path)
        elif os.name == "nt":
            # Windows rename fails if the destination appeared during transfer.
            stage.rename(path)
        else:
            # Exclusive publication even if someone created the target meanwhile.
            os.link(stage, path)
        ensure_current(path, source)
    finally:
        if stage:
            stage.unlink(missing_ok=True)


async def apply_batch(link, data, rows, action, selected, report, closed):
    host = data["player"] == "one"
    target = host == action.endswith("host")
    batch = Path(data["inventory"]).parent / "file-backups" / secrets.token_hex(8)
    closed()
    for pos, index in enumerate(selected, 1):
        label, first, second = rows[index]
        local, peer = (first, second) if host else (second, first)
        name = (local or peer)[0]
        message = f"{pos}/{len(selected)} · {ACTIONS[action]} · {label}/{name}"
        report(message)
        if data.get("review"):
            data["review"].show("transfer", message)
        path = checked_path(data, label, name)
        if action.startswith("drop"):
            if target:
                ensure_current(path, local)
                backup_file(data, batch, label, path, local)
                closed()
                checked_path(data, label, name)
                ensure_current(path, local)
                path.unlink()
        elif target:
            await receive_file(link, data, batch, label, local, peer, closed)
        else:
            ensure_current(path, local)
            with path.open("rb") as stream:
                while block := stream.read(CHUNK):
                    await link.send(block)
        if target:
            if local:
                report("Резервная копия · " + str(batch / label / name))
            await link.tell(applied=index)
        elif await link.message(TIMEOUT) != {"applied": index}:
            raise ValueError("Нет подтверждения записи файла")


async def send_index(link, index, groups):
    records = [[k[0], *v] for k, v in index.items() if k[0] in groups]
    if len(records) > MAX_ITEMS:
        raise ValueError("Слишком много файлов в описи")
    await link.tell(count=len(records))
    for offset in range(0, len(records), 16):
        await link.tell(files=records[offset:offset+16])


async def read_index(link, groups):
    count = (await link.message(TIMEOUT)).get("count")
    if type(count) is not int or not 0 <= count <= MAX_ITEMS:
        raise ValueError("Некорректное число файлов")
    result = {}
    while len(result) < count:
        part = (await link.message()).get("files")
        if not isinstance(part, list) or not 1 <= len(part) <= min(16, count - len(result)):
            raise ValueError("Некорректная часть описи")
        for label, name, size, sha in part:
            if (label not in groups or not isinstance(name, str) or len(name) > 1024 or
                    type(size) is not int or not 0 <= size <= 64 * 1024**3 or
                    not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha)):
                raise ValueError("Недопустимая запись в описи")
            safe_name(name)
            key = label, name.lower()
            if key in result:
                raise ValueError("Повторяющийся путь в описи")
            result[key] = (name, size, sha)
    return result


async def reconcile(link, data, report, closed):
    host = data["player"] == "one"
    ui = data["review"]
    while True:
        await link.tell(groups=data["groups"], content=data["content"])
        summary = await link.message(TIMEOUT)
        changed = {k for k in LABELS if summary["groups"].get(k) != data["groups"].get(k)}
        if not changed:
            if data["content"] != summary["content"]:
                raise ValueError("Несовместимый формат описи")
            ui.show("match", len(data["index"]))
            return
        local = {k: v for k, v in data["index"].items() if k[0] in changed}
        if host:
            await send_index(link, local, changed)
            remote = await read_index(link, changed)
        else:
            remote = await read_index(link, changed)
            await send_index(link, local, changed)
        rows = differences(local, remote) if host else differences(remote, local)
        if not rows:
            raise ValueError("Проверка описи не дала однозначного результата")
        token = hashlib.sha256(canonical(rows)).hexdigest()
        ui.show("diff", rows)
        report(f"Различий в описи · {len(rows)}. Выбор файлов на ПК гостя.")
        while True:
            if host:
                plan = await link.message(TIMEOUT)
                if plan.get("token") != token:
                    raise ValueError("Описи разошлись, повторите подключение.")
                action, selected = plan["action"], plan["selected"]
                validate_plan(rows, action, selected)
                accepted = await ui.decide("approve", rows, action, selected)
                await link.tell(accepted=accepted is True)
            else:
                action, selected = await ui.decide("choose", rows)
                validate_plan(rows, action, selected)
                await link.tell(action=action, selected=selected, token=token)
                accepted = (await link.message(TIMEOUT)).get("accepted") is True
            if accepted:
                break
            report("Отклонено. Файлы не изменены. Выберите другое действие.")
        # A local rejection (including a game opened during approval) must
        # stop both sides before the first file can be replaced or removed.
        closed()
        ui.show("transfer", "Проверяю выбранные файлы на обоих ПК…")
        for index in selected:
            label, first, second = rows[index]
            local = first if host else second
            path = checked_path(data, label, (local or first or second)[0])
            await asyncio.to_thread(ensure_current, path, local)
        closed()
        await link.tell(prepared=True)
        if await link.message(TIMEOUT) != {"prepared": True}:
            raise ValueError("Второй ПК не подтвердил готовность к изменению файлов")
        await apply_batch(link, data, rows, action, selected, report, closed)
        report("Повторная проверка описи…")
        await asyncio.to_thread(scan, data, report)
