"""Coordinate setup with the normal authoritative game server, in one launcher."""
import asyncio
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

from .authoritative_net import AuthoritativeServer
from .checkpoints import MAX_ARCHIVE, digest_file
from .client import connect
from .content_sync import reconcile
from .pairing import address, Beacon, CHUNK, discover, Link, pin, PORT
from .quick_setup import create_host_room, publish, VERSION
from .save_check import require_allowed
from .session import tree_hash

GAME_PORT = 37464


async def send_city(link, path, sha, name, checkpoint=None):
    size = path.stat().st_size
    await link.tell(size=size, sha=sha, name=name, checkpoint=checkpoint)
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            await link.send(chunk)
    if await link.message(300) != {"installed": sha}:
        raise ValueError("Получатель не подтвердил проверку города")


async def receive_city(link, header, saves, report, expected=None, closed=None, *, backup=False):
    size, sha, cid = header["size"], header["sha"], header["checkpoint"]
    if (type(size) is not int or not 1 <= size <= MAX_ARCHIVE or not re.fullmatch("[0-9a-f]{64}", sha)
            or (expected is not None and cid is not None)
            or (expected is None and (not isinstance(cid, str) or not re.fullmatch("[0-9a-f]{16}", cid)
                                      or header["name"] != f"Coop_{cid}.sims3"))):
        raise ValueError("Недопустимые параметры сохранения")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "city.zip"
        done, mark = 0, 0
        with path.open("xb") as target:
            while done < size:
                chunk = await link.read()
                done += len(chunk)
                if done > size:
                    raise ValueError("Превышен размер сохранения")
                target.write(chunk)
                if done * 10 // size > mark:
                    mark = done * 10 // size
                    report(f"Получаю город · {mark * 10}%")
        if await asyncio.to_thread(digest_file, path) != sha:
            raise ValueError("Ошибка проверки архива")
        report("Проверяю копию для хранения вне Saves…" if backup else "Проверяю город и добавляю копию в Saves…")
        if closed:
            closed()
        # Do not let Stop remove the temporary ZIP while a worker is reading it.
        install = asyncio.create_task(asyncio.to_thread(publish, path, saves, sha, header["name"], expected, cid))
        try:
            city = await asyncio.shield(install)
        except asyncio.CancelledError:
            await asyncio.gather(install, return_exceptions=True)
            raise
        await link.tell(installed=sha)
        return city


async def probe(ip, port, invitation):
    await connect(ip, port, invitation, invitation["player"], None, invitation["manifest"], protocol=2, probe=True)


class Room:
    def __init__(self, data, ip, report, game_port=GAME_PORT, port=PORT, *, closed=None):
        self.data, self.ip, self.report = data, address(ip), report
        self.game_port, self.port = game_port, port
        self.discovery_port = port
        self.code = f"{secrets.randbelow(10**8):08d}"
        self.claimed = self.busy = False
        self.attempts = 0
        self.tasks = set()
        self.beacon = self.transfer = self.game = None
        self.reverse = data.get("guest_city", False)
        self.deferred = self.reverse or bool(data.get("review"))
        if self.deferred and closed is None:
            raise ValueError("Для получения города необходимо проверить, что игра закрыта")
        self.closed = closed
        self.ready = asyncio.Event()
        self.failed = False
        self.server = None

    async def open_game(self):
        self.server = AuthoritativeServer(self.data["server"], Path(self.data["config"]).parent / "authority")
        await self.game.start_serving()
        await probe(self.ip, self.game_port, json.loads(Path(self.data["invite"]).read_text(encoding="utf-8")))

    async def handle_game(self, reader, writer):
        await self.server.handle(reader, writer)

    async def start(self):
        try:
            # Reserve the port before showing the code. A guest-provided city
            # must be verified locally before creating the game credentials.
            self.game = await asyncio.start_server(self.handle_game, self.ip, self.game_port, start_serving=False)
            self.game_port = self.game.sockets[0].getsockname()[1]
            if not self.deferred:
                await self.open_game()
                self.ready.set()
            self.deadline = time.monotonic() + 1800
            self.transfer = await asyncio.start_server(self.accept, self.ip, self.port)
            self.port = self.transfer.sockets[0].getsockname()[1]
            try:
                # Port 0 is used by isolated tests: let Windows allocate each
                # transport separately, as a free TCP port can be busy on UDP.
                self.beacon, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                    Beacon, local_addr=("0.0.0.0", self.discovery_port))
                self.discovery_port = self.beacon.get_extra_info("sockname")[1]
            except OSError:
                self.report("Автопоиск недоступен. Гость может указать IP хоста вручную.")
            self.expiry = asyncio.get_running_loop().call_later(1800, self.expire)
        except BaseException:
            await self.close()
            raise

    def stop_pairing(self):
        if self.beacon:
            self.beacon.close()
        if self.transfer:
            self.transfer.close()
        if hasattr(self, "expiry"):
            self.expiry.cancel()

    def expire(self):
        self.stop_pairing()
        if not self.claimed:
            self.failed = True
            self.report("Код больше не действует. Остановите комнату и создайте новую.")

    async def accept(self, reader, writer):
        if self.busy or self.claimed or self.attempts >= 6 or time.monotonic() >= self.deadline:
            writer.close()
            return
        self.busy = True
        self.tasks.add(asyncio.current_task())
        try:
            self.attempts += 1
            link = await Link.open(reader, writer, self.code, True)
            request = await link.message()
            if request.get("guest_city", False) is not self.reverse:
                await link.tell(direction_error=True)
                self.report("Установите одинаковое значение «Город гостя» на обоих ПК.")
                return
            self.external_backups = self.reverse or request.get("external_backups") is True
            review = self.data.get("review") and request.get("review") is True
            if not review and request.get("content") != self.data["content"]:
                await link.tell(mismatch=self.data["groups"])
                self.report("У гостя отличается установленный контент. Передача не началась.")
                return
            # Consume the code before releasing a credential, even if the
            # connection is lost before receipt of the final archive block.
            self.claimed = True
            self.stop_pairing()
            if review:
                await link.tell(review=True)
                await reconcile(link, self.data, self.report, self.closed)
            if self.deferred and not self.reverse:
                self.closed()
                create_host_room(self.data, self.data["save"], {"game_version": VERSION,
                                 "content_sha256": self.data["content"], "save_sha256": self.data["city_hash"]})
                await self.open_game()
            if self.reverse:
                city_hash = request.get("city_hash")
                if not isinstance(city_hash, str) or not re.fullmatch("[0-9a-f]{64}", city_hash):
                    raise ValueError("Нет контрольной суммы города гостя")
                require_allowed(city_hash)
                self.closed()
                await link.tell(send_city=True)
                self.report("Получаю город с ПК гостя…")
                save = await receive_city(link, await link.message(), Path(self.data["saves"]), self.report,
                                          city_hash, self.closed)
                manifest = {"game_version": VERSION, "content_sha256": self.data["content"], "save_sha256": city_hash}
                create_host_room(self.data, save, manifest)
                await self.open_game()
            await link.tell(invite=self.data["guest"])
            if self.reverse:
                if await link.message(90) != {"confirmed": city_hash}:
                    raise ValueError("Гость не подтвердил исходный город")
            else:
                self.report("Код принят. Отправляю копию города…")
                await send_city(link, self.data["archive"], self.data["sha"], Path(self.data["save"]).name)
            self.ready.set()
            self.report("Город проверен на обоих ПК. Откройте его и оставьте игру на паузе.")
            await self.push_checkpoints(link)
        except Exception as exc:
            if self.claimed and not self.ready.is_set():
                self.failed = True
            if self.claimed and not self.ready.is_set() and isinstance(exc, (ValueError, OSError)):
                self.report("Не удалось подготовить комнату. " + str(exc))
            self.report("Передача прервана. Для повторного входа создайте новую комнату." if self.claimed
                        else "Связь с гостем прервалась или код неверен. Повторите вход.")
        finally:
            writer.close()
            self.tasks.discard(asyncio.current_task())
            self.busy = False
            if not self.claimed and self.attempts >= 6:
                self.expire()

    async def push_checkpoints(self, link):
        last = 0
        while True:
            row = self.server.journal.db.execute(
                "SELECT rowid, id, digest FROM checkpoints WHERE rowid > ? ORDER BY rowid LIMIT 1", (last,)).fetchone()
            if row:
                last, cid, sha = row
                if not re.fullmatch("[0-9a-f]{16}", cid):
                    continue
                self.report("Передаю новое сохранение гостю…")
                await send_city(link, self.server.store.folder / (cid + ".zip"), sha, f"Coop_{cid}.sims3", cid)
                self.report(f"Гость подтвердил резервную копию Coop_{cid} вне Saves." if self.external_backups
                            else f"Гость подтвердил сохранение Coop_{cid}.")
            else:
                await link.tell(ping=True)
                if await link.message() != {"pong": True}:
                    raise ValueError("Потеряно подтверждение гостя")
                await asyncio.sleep(2)

    async def close(self):
        self.stop_pairing()
        if self.game:
            self.game.close()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)
        if self.server:
            await self.server.close()
        for listener in (self.game, self.transfer):
            if listener:
                await listener.wait_closed()


async def join(data, ip, code, report, closed, port=PORT, game_port=GAME_PORT):
    ip = address(ip) if ip else await discover(port)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), 10)
    try:
        try:
            link = await Link.open(reader, writer, pin(code), False)
        except Exception as exc:
            raise ValueError("Проверьте код и IP хоста. Код действует 30 минут для одного гостя.") from exc
        reverse = data.get("guest_city", False)
        await link.tell(content=data["content"], guest_city=reverse, city_hash=data.get("city_hash"),
                        review=bool(data.get("review")), external_backups=True)
        reply = await link.message()
        if reply.get("review") is True and data.get("review"):
            await reconcile(link, data, report, closed)
            reply = await link.message()
        if reply.get("direction_error"):
            raise ValueError("На обоих ПК настройка «Город гостя» должна совпадать.")
        if "mismatch" in reply:
            other = reply["mismatch"]
            diff = [k for k in ("Игра и DLC", "DCCache", "Mods", "InstalledWorlds")
                    if other.get(k) != data["groups"].get(k)]
            raise ValueError("Содержимое двух ПК отличается. Проверьте " + ", ".join(diff))
        if reverse:
            if reply != {"send_city": True}:
                raise ValueError("Хост не принимает город гостя. Проверьте версию и настройку «Город гостя».")
            closed()
            save = Path(data["save"])
            if await asyncio.to_thread(tree_hash, save) != data["city_hash"]:
                raise ValueError("Город изменился во время подключения.")
            report("Отправляю выбранный город хосту…")
            await send_city(link, data["archive"], data["sha"], save.name)
            reply = await link.message()
        invite = reply["invite"]
        manifest = invite["manifest"]
        if (invite["player"] != "two" or manifest["protocol"] != 2 or manifest["game_version"] != VERSION
                or manifest["content_sha256"] != data["content"] or invite["root_hashes"] != list(data["groups"].values())
                or not re.fullmatch("[0-9a-f]{64}", manifest["save_sha256"])):
            raise ValueError("Не совпадают настройки комнаты")
        require_allowed(manifest["save_sha256"])
        await probe(ip, game_port, invite)
        if reverse:
            if manifest["save_sha256"] != data["city_hash"]:
                raise ValueError("Хост подтвердил другой город.")
            closed()
        else:
            save = await receive_city(link, await link.message(), Path(data["saves"]), report, manifest["save_sha256"], closed)
        folder = Path(data["inventory"]).parent
        with (folder / "guest.json").open("x", encoding="utf-8") as file:
            json.dump(invite, file)
        link.backups = Path(data["backups"])
        if reverse:
            await link.tell(confirmed=data["city_hash"])
        data.update(host=ip, save=str(save), invite=str(folder / "guest.json"))
        return link
    except BaseException:
        writer.close()
        raise


async def follow(link, saves, report):
    while True:
        header = await link.message(90)
        if header == {"ping": True}:
            await link.tell(pong=True)
        else:
            backups = Path(link.backups)
            if backups.resolve().is_relative_to(Path(saves).resolve()):
                raise ValueError("Выберите каталог резервных копий вне Saves.")
            city = await receive_city(link, header, backups, report, backup=True)
            report(f"Резервная копия вне Saves · {city}")
