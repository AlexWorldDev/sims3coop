"""Quick-start view. Only the Tk thread reads or writes widget state."""
import asyncio
from contextlib import suppress
import json
from pathlib import Path
import secrets
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, filedialog

from .pairing import address, local_addresses, pin
from .content_ui import InventoryWindow, Review
from .paths import WORKSPACE
from .quick_room import Room, follow, join
from .quick_setup import cities, find_game, prepare
from .recovery import LaunchTrace


async def session(data, ip, code, emit, stop, closed):
    """Keep the game server and save channel alive until Stop or window close."""
    if data["player"] == "one":
        room = Room(data, ip, emit, closed=closed)
        try:
            await room.start()
            data.update(host=ip, bind=ip)
            if room.deferred:
                emit(("waiting", data, room.code))
                while not room.ready.is_set():
                    if stop.is_set() or room.failed:
                        return
                    await asyncio.sleep(.2)
            emit(("ready", data, "" if room.deferred else room.code))
            while not stop.is_set():
                await asyncio.sleep(.2)
        finally:
            await room.close()
    else:
        emit("Ищу хоста и проверяю код…")
        joining = asyncio.create_task(join(data, ip, code, emit, closed))
        while not joining.done():
            if stop.is_set():
                joining.cancel()
                await asyncio.gather(joining, return_exceptions=True)
                return
            await asyncio.wait({joining}, timeout=.2)
        link = joining.result()
        task = asyncio.create_task(follow(link, data["saves"], emit))
        try:
            emit(("ready", data, ""))
            while not stop.is_set():
                if task.done():
                    task.result()
                await asyncio.sleep(.2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await link.close()


class QuickPanel:
    def __init__(self, app, frame, closed):
        self.app, self.closed, self.frame = app, closed, frame
        self.stop = threading.Event()
        self.thread = None
        self.ready = self.active = False
        self.settings = WORKSPACE / "local/quick-settings.json"
        try:
            prefs = json.loads(self.settings.read_text(encoding="utf-8"))
            if not isinstance(prefs, dict):
                prefs = {}
        except (OSError, ValueError):
            prefs = {}
        v = app.values
        v["game"].set(find_game(prefs.get("game")))
        if isinstance(prefs.get("saves"), str) and prefs["saves"] and Path(prefs["saves"]).is_dir():
            v["saves"].set(prefs["saves"])
        self.mode = tk.StringVar(value="two" if prefs.get("player") == "two" else "one")
        self.reverse = tk.BooleanVar(value=prefs.get("guest_city") is True)
        self.city, self.code = tk.StringVar(), tk.StringVar()
        ips = local_addresses()
        self.ip = tk.StringVar(value=ips[0] if ips else "")
        self.manual = tk.StringVar()
        frame.columnconfigure(1, weight=1)
        roles = ttk.Frame(frame)
        roles.grid(row=0, column=0, columnspan=3, sticky="w", pady=6)
        for label, key in (("Хост · создать комнату", "one"), ("Гость · войти по коду", "two")):
            ttk.Radiobutton(roles, text=label, variable=self.mode, value=key, command=self.switch).pack(side="left", padx=8)
        ttk.Checkbutton(roles, text="Город гостя", variable=self.reverse, command=self.switch).pack(side="left", padx=16)
        ttk.Label(frame, text="Папка игры").grid(row=1, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(frame, textvariable=v["game"]).grid(row=1, column=1, sticky="ew")
        ttk.Button(frame, text="Обзор", command=lambda: app.pick("game", "folder")).grid(row=1, column=2, padx=6)
        self.host_fields, self.guest_fields = ttk.Frame(frame), ttk.Frame(frame)
        for fields in (self.host_fields, self.guest_fields):
            fields.grid(row=2, column=0, columnspan=3, sticky="ew", pady=8)
            fields.columnconfigure(1, weight=1)
        self.city_fields = ttk.Frame(frame)
        self.city_fields.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        self.city_fields.columnconfigure(1, weight=1)
        ttk.Label(self.city_fields, text="Мой город").grid(row=0, column=0, padx=(0, 15))
        self.choices = ttk.Combobox(self.city_fields, textvariable=self.city, state="readonly", postcommand=self.refresh)
        self.choices.grid(row=0, column=1, sticky="ew")
        ttk.Button(self.city_fields, text="Другой…", command=self.pick_city).grid(row=0, column=2, padx=6)
        ttk.Label(self.host_fields, text="Мой IP").grid(row=0, column=0, padx=(0, 18))
        ttk.Combobox(self.host_fields, values=ips, textvariable=self.ip, width=17).grid(row=0, column=1, sticky="w")
        ttk.Label(self.guest_fields, text="Код хоста").grid(row=0, column=0, padx=(0, 10))
        ttk.Entry(self.guest_fields, textvariable=self.code, font=("Consolas", 14)).grid(row=0, column=1, sticky="ew")
        ttk.Label(self.guest_fields, text="IP хоста · пусто для автопоиска").grid(row=0, column=2, padx=12)
        ttk.Entry(self.guest_fields, textvariable=self.manual, width=18).grid(row=0, column=3, padx=6)
        self.hint = tk.StringVar()
        ttk.Label(frame, textvariable=self.hint, wraplength=760).grid(row=4, column=0, columnspan=3, sticky="w")
        self.buttons = ttk.Frame(frame)
        self.buttons.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(10, 4))
        self.action = ttk.Button(self.buttons, command=lambda: app.safely(self.begin), padding=(16, 8))
        self.action.pack(side="left")
        self.play = ttk.Button(self.buttons, text="Запустить Sims 3", command=lambda: app.safely(self.launch_game), state="disabled")
        self.play.pack(side="left", padx=10)
        self.window = self.review = None
        self.show_inventory = ttk.Button(self.buttons, text="Опись файлов", state="disabled", command=lambda: self.window.open())
        self.show_inventory.pack(side="left")
        self.result = tk.StringVar()
        ttk.Label(frame, textvariable=self.result, font=("Segoe UI", 12, "bold"), wraplength=760).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=6)
        self.refresh()
        self.switch()

    def refresh(self):
        self.paths = {p.name: p for p in cities(self.app.values["saves"].get())}
        self.choices.configure(values=list(self.paths))
        current = self.city.get()
        if current not in self.paths and not (Path(current).is_absolute() and Path(current).is_dir()):
            self.city.set(next(iter(self.paths), ""))

    def pick_city(self):
        choice = filedialog.askdirectory(title="Папка сохранения .sims3", initialdir=self.app.values["saves"].get())
        if choice:
            self.city.set(choice)

    def switch(self):
        host = self.mode.get() == "one"
        show, hide = (self.host_fields, self.guest_fields) if host else (self.guest_fields, self.host_fields)
        hide.grid_remove()
        show.grid()
        if host != self.reverse.get():
            self.city_fields.grid()
        else:
            self.city_fields.grid_remove()
        self.action.configure(text="Установить и создать комнату" if host else "Установить и войти")
        self.hint.set("Закройте игру. Гость по коду получит копию выбранного города и следующих общих сохранений."
                      if host else "Закройте игру. Город и последующие сохранения добавятся в Saves отдельными копиями.")
        if self.reverse.get():
            self.hint.set("Оба включите «Город гостя». Гость передаёт город хосту. Новые сохранения хоста на ПК гостя останутся вне Saves.")
            if not host:
                self.action.configure(text="Войти и отправить мой город")
        self.app.player.set(self.mode.get())
        self.app.role_changed()
        if host:
            self.app.save_button.state(["!disabled"])
        else:
            self.app.save_label.set("Копии вне Saves" if self.reverse.get() else "Копии приходят автоматически")
            self.app.save_button.state(["disabled"])

    def launch_game(self):
        if not self.ready:
            raise ValueError("Сначала подготовьте комнату.")
        self.closed()
        game = Path(self.app.value("game"))
        exe = game / "TS3W.exe"
        if not exe.is_file():
            raise ValueError("Не найден TS3W.exe в выбранной папке игры.")
        trace = LaunchTrace(self.app.value("saves"))
        process = subprocess.Popen([str(exe)], cwd=game)
        self.app.launch_trace = trace

        def check_exit():
            if self.app.closing or self.app.launch_trace is not trace:
                return
            trace.exit_code = process.poll()
            if trace.exit_code is None:
                self.app.root.after(1000, check_exit)
            else:
                self.app.messages.put(f"Игра закрыта · 0x{trace.exit_code & 0xffffffff:08X}. "
                                      "При вылете откройте «Сбой игры» → «Копировать отчёт».")
        check_exit()

    def begin(self):
        app = self.app
        if self.active or app.closing or any(job.poll() is None for job in app.jobs.values()):
            raise ValueError("Сначала нажмите «Остановить всё» и дождитесь завершения.")
        host = self.mode.get() == "one"
        reverse = self.reverse.get()
        source = self.paths.get(self.city.get(), self.city.get()) if host != reverse else None
        if host != reverse and not source:
            raise ValueError("Выберите сохранённый город. Если городов нет, создайте и сохраните один в игре.")
        ip = self.ip.get().strip() if host else self.manual.get().strip()
        if host and not ip:
            raise ValueError("Не найден адрес локальной сети. Выберите IP хоста.")
        if ip:
            address(ip)
        code = "" if host else pin(self.code.get())
        if not app.values["game"].get().strip():
            choice = filedialog.askdirectory(title="Выберите папку The Sims 3 или Game\\Bin")
            if not choice:
                return
            app.values["game"].set(choice)
        game, saves = app.value("game"), app.value("saves")
        self.stop.clear()
        self.active, self.ready = True, False
        self.result.set("Подготовка комнаты…")
        app.tabs.tab(app.manual, state="disabled")
        for child in self.children():
            child.state(["disabled"])
        if self.window:
            self.window.win.destroy()
        self.window = InventoryWindow(app.root, not host)
        self.review = Review(app.messages.put, self.stop)
        self.show_inventory.state(["!disabled"])
        self.thread = threading.Thread(target=self.worker, args=(game, saves, source, ip, code, reverse), daemon=True)
        self.thread.start()

    def children(self):
        def walk(parent):
            for widget in parent.winfo_children():
                if isinstance(widget, (ttk.Button, ttk.Radiobutton, ttk.Checkbutton, ttk.Entry)):
                    yield widget
                yield from walk(widget)
        return walk(self.frame)

    def worker(self, game, saves, source, ip, code, reverse=False):
        emit = self.app.messages.put
        folder = WORKSPACE / "local" / ("quick-" + secrets.token_hex(8))
        def report(message):
            if self.stop.is_set():
                raise InterruptedError()
            emit(message)
        try:
            data = prepare(game, saves, folder, report, self.closed, source, guest_city=reverse, review=self.review)
            if not self.stop.is_set():
                asyncio.run(session(data, ip, code, emit, self.stop, self.closed))
        except InterruptedError:
            pass
        except Exception as exc:
            if not self.stop.is_set():
                if isinstance(exc, (EOFError, ConnectionError, TimeoutError)):
                    message = "Связь потеряна. Проверьте сеть и IP. Для повторного входа создайте новую комнату."
                elif getattr(exc, "winerror", None) == 10048:
                    message = "Порт занят. Закройте старый лаунчер и остановите предыдущую комнату."
                else:
                    message = str(exc) or type(exc).__name__
                emit("Ошибка настройки · " + message)
        finally:
            emit(("done",))

    def event(self, event):
        app = self.app
        if event[0] == "inventory":
            if not self.stop.is_set():
                self.window.event(*event[1:])
            return
        if event[0] == "done":
            self.active = self.ready = False
            self.window.finish()
            self.window.win.withdraw()
            app.tabs.tab(app.manual, state="normal")
            for child in self.children():
                child.state(["!disabled"])
            self.play.state(["disabled"])
            self.result.set("")
            self.refresh()
            if self.stop.is_set():
                app.messages.put("Комната закрыта.")
            return
        if self.stop.is_set():
            return
        _, data, code = event
        if event[0] == "waiting":
            self.window.win.withdraw()
            self.result.set(f"Код гостя   {code[:4]} {code[4:]}    ·    IP {data['host']}")
            app.messages.put("Сообщите гостю код и дождитесь проверки файлов и города перед запуском игры.")
            return
        self.ready = True
        self.window.win.withdraw()
        self.play.state(["!disabled"])
        self.switch()
        for key in ("game", "saves", "save", "host", "bind", "inventory", "invite", "config"):
            if key in data:
                app.values[key].set(data[key])
        app.values["pid"].set("")
        self.code.set("")
        prefix = f"Код гостя   {code[:4]} {code[4:]}    ·    IP {data['host']}\n" if code else ""
        self.result.set(prefix + "В игре выберите " + Path(data["save"]).stem)
        app.messages.put("Сервер готов. Сообщите гостю код, он действует 30 минут." if code else
                         "Город установлен. В игре загрузите его, выберите семью и поставьте на паузу.")
        with suppress(OSError):
            self.settings.write_text(json.dumps({k: data[k] for k in ("game", "saves", "player", "guest_city")}), encoding="utf-8")
