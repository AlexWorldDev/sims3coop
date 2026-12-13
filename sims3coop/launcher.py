"""Small local Windows launcher; subprocesses never outlive this window."""
import os
import csv
from pathlib import Path
import queue
import re
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .paths import RESOURCES, WORKSPACE as ROOT, worker_command
from .recovery import disable_coop, install_probe, profile_for, relocate_city, report, script_only, set_windowed
from .save_check import blocked, inspect_city, set_blocked


def require_closed_game():
    if os.name != "nt":
        return
    result = subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"), "/FO", "CSV", "/NH"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
                            timeout=10)
    names = {row[0].lower() for row in csv.reader(result.stdout.decode("ascii", "replace").splitlines())
             if len(row) > 1 and row[1].isdigit()}
    if result.returncode or not names:
        raise ValueError("Не удалось проверить, закрыта ли игра.")
    if names.intersection(("ts3w.exe", "ts3.exe", "sims3launcher.exe", "sims3launcherw.exe")):
        raise ValueError("Сначала закройте игру и официальный лаунчер The Sims 3.")


def select_pid(text):
    pids = [int(row[1]) for row in csv.reader(text.splitlines())
            if len(row) >= 2 and row[0].lower() in ("ts3w.exe", "ts3.exe") and row[1].isdigit()]
    if len(pids) != 1:
        raise ValueError("Нужно запустить одну игру и загрузить семью или вручную указать PID.")
    return pids[0]


def documents():
    if os.name == "nt":
        import ctypes
        path = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, path) == 0:
            return Path(path.value)
    return Path.home() / "Documents"


class Launcher:
    closing = False
    launch_trace = None

    def __init__(self, root):
        self.root, self.jobs, self.messages = root, {}, queue.Queue()
        root.title("Sims 3 Co-op · Быстрый старт")
        root.geometry("960x" + str(min(850, max(620, root.winfo_screenheight() - 95))))
        root.minsize(830, 620)
        root.protocol("WM_DELETE_WINDOW", self.close)
        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        heading = ttk.Frame(box)
        heading.pack(fill="x")
        ttk.Button(heading, text="Сбой игры", command=self.troubleshoot).pack(side="right")
        ttk.Label(heading, text="The Sims 3 · Вместе в одном городе", font=("Segoe UI", 18, "bold")).pack(side="left")
        ttk.Label(box, text="Экспериментальная сборка · Закройте игру перед настройкой. Оставьте лаунчер открытым до конца игры.",
                  wraplength=850).pack(anchor="w", pady=(4, 8))
        self.tabs = ttk.Notebook(box)
        self.tabs.pack(fill="x")
        quick = ttk.Frame(self.tabs, padding=10)
        self.manual = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(quick, text="  Быстрый старт  ")
        self.tabs.add(self.manual, text="  Ручная настройка  ")
        form = ttk.Frame(self.manual)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.values = {}
        rows = [
            ("game", "Папка Game\\Bin", "", "folder"),
            ("save", "Общий исходный сейв .sims3", "", "folder"),
            ("inventory", "Опись контента этого ПК", str(ROOT / "local/content.json"), "file"),
            ("invite", "Приглашение этого игрока", str(ROOT / "local/room-v3/host.json"), "file"),
            ("config", "Настройка сервера хоста", str(ROOT / "local/room-v3/server.json"), "file"),
            ("saves", "Папка Saves на этом ПК", str(documents() / "Electronic Arts/The Sims 3/Saves"), "folder"),
            ("host", "IP сервера / VPN", "127.0.0.1", None),
            ("bind", "Адрес сервера для запуска", "127.0.0.1", None),
            ("pid", "PID игры (пусто — авто)", "", None),
        ]
        for row, (key, label, initial, picker) in enumerate(rows):
            value = self.values[key] = tk.StringVar(value=initial)
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=2)
            ttk.Entry(form, textvariable=value).grid(row=row, column=1, sticky="ew", pady=2)
            if picker:
                ttk.Button(form, text="Обзор", command=lambda k=key, p=picker: self.pick(k, p)).grid(row=row, column=2, padx=(8, 0))
        self.player = tk.StringVar(value="one")
        ttk.Label(form, text="Игрок").grid(row=len(rows), column=0, sticky="w", pady=4)
        options = ttk.Frame(form)
        options.grid(row=len(rows), column=1, sticky="w")
        role = ttk.Combobox(options, textvariable=self.player, values=("one", "two"), state="readonly", width=12)
        role.pack(side="left")
        role.bind("<<ComboboxSelected>>", self.role_changed)
        self.allow_shared = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="Разрешить общую семью при создании комнаты",
                        variable=self.allow_shared).pack(side="left", padx=12)
        actions = ttk.Frame(self.manual)
        actions.pack(fill="x", pady=(6, 4))
        setup = [("Установить комплект", self.install_kit)] if (RESOURCES / "kit/hashes.json").exists() else [("Собрать оба пакета", self.build_engine)]
        for label, callback in setup + [("Опись контента", self.make_inventory), ("Приглашения", self.create),
                                        ("Сверить комнату", self.verify), ("Демо без игры", self.demo)]:
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=(0, 8))
        manual_net = ttk.Frame(self.manual)
        manual_net.pack(fill="x")
        for label, callback in (("Запустить сервер", self.server), ("Проверить связь", self.probe)):
            ttk.Button(manual_net, text=label, command=callback).pack(side="left", padx=(0, 8))
        controls = ttk.Frame(box)
        controls.pack(fill="x", pady=6)
        self.save_label = tk.StringVar(value="Сохранить город")
        for label, callback in (("Подключить игру", self.join),
                                ("Остановить всё", self.stop), ("Инструкция", self.open_readme)):
            ttk.Button(controls, text=label, command=callback).pack(side="left", padx=(0, 8))
        self.save_button = ttk.Button(controls, textvariable=self.save_label, command=self.checkpoint)
        self.save_button.pack(side="left")
        from .quick_ui import QuickPanel
        self.quick = QuickPanel(self, quick, require_closed_game)
        self.tabs.bind("<<NotebookTabChanged>>", self.tab_changed)
        self.status = tk.StringVar(value="Выберите роль и нажмите кнопку установки.")
        ttk.Label(box, textvariable=self.status, wraplength=850).pack(anchor="w", pady=(0, 8))
        self.log = tk.Text(box, height=13, bg="#16202a", fg="#e5edf5", font=("Consolas", 10), state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        root.after(100, self.poll)

    def tab_changed(self, event=None):
        if self.tabs.index("current") == 0:
            self.quick.switch()
            self.quick.refresh()
        else:
            self.save_button.state(["!disabled"])
            self.role_changed()

    def pick(self, key, kind):
        path = filedialog.askdirectory() if kind == "folder" else filedialog.askopenfilename(filetypes=[("JSON", "*.json"), ("Все файлы", "*.*")])
        if path:
            self.values[key].set(path)

    def value(self, key):
        value = self.values[key].get().strip()
        if not value:
            raise ValueError("Заполните поле: " + key)
        return value

    def role_changed(self, event=None):
        self.save_label.set("Сохранить город" if self.player.get() == "one" else "Скачать копию")
        invitation = Path(self.values["invite"].get())
        if invitation.name in ("host.json", "guest.json"):
            self.values["invite"].set(str(invitation.with_name("host.json" if self.player.get() == "one" else "guest.json")))

    def install_kit(self):
        def prepare():
            saves = Path(self.value("saves"))
            if saves.name.lower() != "saves" or not saves.parent.is_dir():
                raise ValueError("Выберите папку Saves в пользовательской папке The Sims 3")
            mods = saves.parent / "Mods"
            if messagebox.askokcancel("Установка", f"Сначала закройте игру. Установить два пакета в {mods}? Предыдущие версии и кэш будут скопированы в local/install-backups."):
                require_closed_game()
                self.start("установка", ["install-kit", "--game-bin", self.value("game"), "--mods", str(mods)])
        self.safely(prepare)

    def troubleshoot(self):
        self.safely(self.open_recovery)

    def open_recovery(self):
        saves = Path(self.value("saves"))
        profile = profile_for(saves)
        game = self.values["game"].get().strip()
        window = tk.Toplevel(self.root)
        window.title("Сбой игры — диагностика запуска")
        window.transient(self.root)
        window.grab_set()
        box = ttk.Frame(window, padding=12)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=f"Профиль · {profile}\n\n"
                  "Проверить город можно прямо из резервной папки. Если меню потемнело после передачи, закройте игру "
                  "и уберите из Saves проблемную копию Coop_… .sims3. Её можно вернуть из Sims3Coop-Hidden.",
                  wraplength=660).pack(anchor="w")
        cities = ttk.Frame(box)
        cities.pack(fill="x", pady=(8, 0))
        actions = ttk.Frame(box)
        actions.pack(fill="x", pady=8)
        from tkinter.scrolledtext import ScrolledText
        text = ScrolledText(box, width=80, height=16, wrap="word", font=("Consolas", 10), state="disabled")
        text.pack(fill="both", expand=True)
        status = tk.StringVar(value="Закройте это окно, чтобы изменить путь Saves.")
        ttk.Label(box, textvariable=status, wraplength=660).pack(anchor="w", pady=6)

        def refresh():
            text.configure(state="normal")
            text.delete("1.0", "end")
            try:
                text.insert("end", report(saves, game, self.launch_trace))
            finally:
                text.configure(state="disabled")

        def apply_change(action, question):
            if self.closing or self.quick.active or any(job.poll() is None for job in self.jobs.values()):
                raise ValueError("Сначала завершите операции лаунчера.")
            if not messagebox.askokcancel("Сбой игры", question + f"\n\n{profile}", parent=window):
                return
            require_closed_game()
            backup = action(saves)
            status.set(f"Готово. Резервная копия в {backup}" if backup else
                       "Установлен только контрольный XML. После проверки нажмите «Отключить кооп».")
            self.messages.put(status.get())
            refresh()

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(text.get("1.0", "end-1c"))
            status.set("Отчёт скопирован. Перед отправкой просмотрите текст.")

        def inspect():
            if self.quick.active or self.closing or any(job.poll() is None for job in self.jobs.values()):
                raise ValueError("Сначала нажмите «Остановить всё» и дождитесь завершения.")
            choice = filedialog.askdirectory(parent=window, title="Проверить папку .sims3 без установки",
                                            initialdir=profile.parent)
            if not choice:
                return
            result = queue.Queue()
            status.set("Проверяю город без загрузки в игру…")
            check_button.state(["disabled"])

            def read_city():
                try:
                    result.put(inspect_city(choice))
                except Exception as exc:
                    result.put((None, str(exc)))

            def finish():
                if not window.winfo_exists():
                    return
                try:
                    fingerprint, details = result.get_nowait()
                except queue.Empty:
                    window.after(100, lambda: self.safely(finish))
                    return
                check_button.state(["!disabled"])
                text.configure(state="normal")
                text.insert("end", "\n\nПроверка города\n" + details)
                text.see("end")
                text.configure(state="disabled")
                if not fingerprint:
                    status.set("Не удалось проверить эту папку.")
                    return
                target = not blocked(fingerprint)
                action = "Заблокировать эту копию" if target else "Снять блокировку этой копии"
                status.set("Проверка завершена. Папка города не изменена.")
                if messagebox.askyesno("Проверка города", f"{Path(choice).name}\n{details}\n\n"
                        f"{action} для быстрого входа на этом ПК?\n"
                        "Учитывается содержимое даже при другом имени. Уже установленные города останутся на месте.",
                        parent=window, default=messagebox.NO):
                    set_blocked(fingerprint, target)
                    status.set(("Блокировка включена · " if target else "Блокировка снята · ") + fingerprint[:12])

            threading.Thread(target=read_city, daemon=True).start()
            window.after(100, lambda: self.safely(finish))

        def move_city(restore):
            if self.closing or self.quick.active or any(job.poll() is None for job in self.jobs.values()):
                raise ValueError("Сначала нажмите «Остановить всё» и дождитесь завершения.")
            start = profile / ("Sims3Coop-Hidden" if restore else "Saves")
            if not start.is_dir():
                raise ValueError("Папка пока не создана. " + str(start))
            choice = filedialog.askdirectory(parent=window, title="Выберите одну папку Coop_… .sims3", initialdir=start)
            if not choice:
                return
            destination = "Saves" if restore else "Sims3Coop-Hidden"
            if messagebox.askokcancel("Перемещение города", f"Перенести {Path(choice).name} в {destination}?", parent=window):
                require_closed_game()
                target = relocate_city(saves, choice, restore=restore)
                self.quick.refresh()
                status.set("Город перемещён в " + str(target))
                self.messages.put(status.get())

        check_button = ttk.Button(cities, text="Проверить город…", command=lambda: self.safely(inspect))
        check_button.pack(side="left", padx=3)
        for label, restore in (("Убрать копию из Saves", False), ("Вернуть копию в Saves", True)):
            ttk.Button(cities, text=label, command=lambda r=restore: self.safely(lambda: move_city(r))).pack(side="left", padx=3)
        if (RESOURCES / "kit/hashes.json").is_file():
            ttk.Button(cities, text="Тест без engine-gates", command=lambda: self.safely(lambda: apply_change(
                script_only, "Оставить только основной скрипт для проверки загрузки? Старые пакеты и кэш попадут в резервную папку. "
                "Запустите игру напрямую, без входа в комнату. Проверьте город без сохранения."))).pack(side="left", padx=3)

        for label, fn in (
            ("Отключить кооп", lambda: apply_change(disable_coop,
                "Перенести пакеты коопа или контрольный пакет в отдельную папку рядом с Saves? Для скриптов будет перенесён и кэш.")),
            ("Тест .package", lambda: apply_change(install_probe,
                "Добавить один контрольный XML без игровых скриптов в пустую папку Packages?")),
            ("Оконный режим", lambda: apply_change(set_windowed,
                "Сделать копию Options.ini и установить fullscreen = 0?")),
            ("Обновить отчёт", refresh), ("Копировать отчёт", copy)):
            ttk.Button(actions, text=label, command=lambda f=fn: self.safely(f)).pack(side="left", padx=3)
        refresh()

    def verify(self):
        self.safely(lambda: self.start("проверка", ["check-room", *self.manifest_args(),
            "--player", self.player.get(), "--invite", self.value("invite")]))

    def start(self, name, args):
        running = {key for key, job in self.jobs.items() if job.poll() is None}
        if self.closing:
            raise ValueError("Лаунчер завершает работу")
        if self.quick.active and name != "подключение":
            raise ValueError("Сначала остановите быструю настройку.")
        if name in running:
            raise ValueError("Уже запущено: " + name)
        if "установка" in running or (name == "установка" and running):
            raise ValueError("Завершите остальные операции перед установкой и дождитесь её окончания.")
        if "опись" in running and name in ("приглашения", "проверка", "подключение"):
            raise ValueError("Дождитесь завершения описи контента")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        process = subprocess.Popen(worker_command(args), cwd=ROOT, env=env,
                                   stdin=subprocess.PIPE if "--launcher-pipe" in args else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   encoding="utf-8", errors="replace", creationflags=flags)
        self.jobs[name] = process
        self.status.set("Запущено: " + name)
        def watch():
            for line in process.stdout:
                self.messages.put("[" + name + "] " + line.rstrip())
            code = process.wait()
            if process.stdin:
                process.stdin.close()
            process.stdout.close()
            self.messages.put(f"[{name}] Завершено, код {code}")
        threading.Thread(target=watch, daemon=True).start()

    def safely(self, callback):
        try:
            callback()
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            messagebox.showerror("Sims 3 Co-op", str(exc))

    def build(self):
        self.safely(lambda: self.start("сборка", ["build", "--game-bin", self.value("game")]))

    def build_engine(self):
        self.safely(lambda: self.start("перехват", ["build-engine", "--game-bin", self.value("game")]))

    def make_inventory(self):
        # Explicit root order makes the result portable across different drive letters.
        messagebox.showinfo("Опись контента", "Выберите папку всей установленной игры вместе с DLC. Затем можно добавить DCCache и Mods.\n\nУ второго игрока должен быть тот же контент в том же порядке папок.")
        first = filedialog.askdirectory(title="Папка игры вместе с DLC")
        if not first:
            return
        folders = [first]
        while messagebox.askyesno("Опись контента", "Добавить ещё папку контента (DCCache или Mods)?"):
            extra = filedialog.askdirectory(title="Дополнительная папка контента")
            if not extra:
                break
            folders.append(extra)
        self.safely(lambda: self.start("опись", ["inventory", *[x for f in folders for x in ("--folder", f)], "--out", self.value("inventory")]))

    def manifest_args(self):
        return ["--save", self.value("save"), "--inventory", self.value("inventory")]

    def create(self):
        def create_room():
            if self.player.get() != "one":
                raise ValueError("Приглашения создаёт хост")
            flags = ["--allow-shared"] if self.allow_shared.get() else []
            folder = Path(self.value("config")).parent
            if folder.exists():
                import uuid
                folder = ROOT / "local" / ("room-" + uuid.uuid4().hex[:10])
            self.start("приглашения", ["create-authority", *self.manifest_args(), *flags, "--out", str(folder)])
            self.values["config"].set(str(folder / "server.json"))
            self.values["invite"].set(str(folder / "host.json"))
            self.messages.put("Для второго игрока — " + str(folder / "guest.json"))
        self.safely(create_room)

    def server(self):
        def listen():
            if self.player.get() != "one":
                raise ValueError("Сервер запускает хост")
            config = Path(self.value("config"))
            self.start("сервер", ["authority-server", "--launcher-pipe", "--config", str(config), "--bind", self.value("bind"),
                                  "--data", str(config.parent / "authority")])
        self.safely(listen)

    def probe(self):
        self.safely(lambda: self.start("связь", ["probe-room", "--invite", self.value("invite"),
            "--player", self.player.get(), "--host", self.value("host")]))

    def join(self):
        def connect():
            if self.tabs.index("current") == 0 and not self.quick.ready:
                raise ValueError("Сначала создайте комнату или войдите по коду.")
            pid = self.values["pid"].get().strip()
            if not pid:
                listing = subprocess.check_output(["tasklist.exe", "/FO", "CSV", "/NH"],
                                                  creationflags=subprocess.CREATE_NO_WINDOW)
                pid = select_pid(listing.decode("ascii", errors="replace"))
            args = ["authority-host" if self.player.get() == "one" else "authority-join", "--launcher-pipe", *self.manifest_args(),
                    "--invite", self.value("invite"), "--host", self.value("host"), "--pid", str(int(pid))]
            if self.player.get() == "one":
                args += ["--saves", self.value("saves")]
            self.start("подключение", args)
            self.connected_role = self.player.get()
        self.safely(connect)

    def checkpoint(self):
        def request():
            process = self.jobs.get("подключение")
            if not process or process.poll() is not None or not process.stdin or process.stdin.closed:
                raise ValueError("Сначала подключите игру")
            if self.connected_role != self.player.get():
                raise ValueError("Верните роль подключённого игрока")
            process.stdin.write("S")
            process.stdin.flush()
            self.status.set("Запрос отправлен. Дождитесь сообщения о завершении.")
        self.safely(request)

    def demo(self):
        self.safely(lambda: self.start("демонстрация протокола", ["authority-demo"]))

    def poll(self):
        # Yield to Tk even when a large inventory keeps filling the queue.
        for _ in range(160):
            try:
                text = self.messages.get_nowait()
            except queue.Empty:
                break
            if isinstance(text, tuple):
                self.quick.event(text)
                continue
            self.log.configure(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
            self.status.set(text)
        self.root.after(100 if self.messages.empty() else 5, self.poll)

    def stop(self):
        self.quick.stop.set()
        self.quick.ready = False
        for name, process in self.jobs.items():
            if process.poll() is None:
                if process.stdin:
                    process.stdin.close()
                elif name not in ("установка", "приглашения", "опись"):
                    process.terminate()
        self.status.set("Завершаем операции. Дождитесь окончания записи файлов и отключения.")

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.stop()
        self.finish_close()

    def finish_close(self):
        # Keep the one-file runtime available until its workers finish cleanup.
        if (self.quick.thread and self.quick.thread.is_alive()) or any(job.poll() is None for job in self.jobs.values()):
            self.root.after(150, self.finish_close)
        else:
            self.root.destroy()

    def open_readme(self):
        window = tk.Toplevel(self.root)
        window.title("Sims 3 Co-op — первый запуск")
        from tkinter.scrolledtext import ScrolledText
        text = ScrolledText(window, width=88, height=28, wrap="word", padx=12, pady=10,
                            font=("Segoe UI", 10))
        text.pack(fill="both", expand=True)
        manual = (RESOURCES / "docs/first-session.md").read_text(encoding="utf-8")
        text.insert("end", re.sub(r"(?m)^#+ ", "", manual.replace("**", "")))
        text.configure(state="disabled")


def launch():
    ROOT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    Launcher(root)
    root.mainloop()
