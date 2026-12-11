"""Small local Windows launcher; subprocesses never outlive this window."""
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parents[1]


class Launcher:
    def __init__(self, root):
        self.root, self.jobs, self.messages = root, {}, queue.Queue()
        root.title("Sims 3 Co-op — разработка 0.2")
        root.geometry("920x750")
        root.minsize(800, 700)
        root.protocol("WM_DELETE_WINDOW", self.close)
        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="The Sims 3 · Вместе в одном городе", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(box, text="Разработка 0.2: новая симуляция у хоста. Полная совместная игра в Sims 3 ещё не готова; ниже — старый прототип подключения.",
                  wraplength=850).pack(anchor="w", pady=(6, 14))
        form = ttk.Frame(box)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.values = {}
        rows = [
            ("game", "Папка Game\\Bin", "", "folder"),
            ("save", "Общий исходный сейв .sims3", "", "folder"),
            ("inventory", "Опись контента этого ПК", str(ROOT / "local/content.json"), "file"),
            ("invite", "Приглашение для двоих", str(ROOT / "local/invite.json"), "file"),
            ("host", "IP сервера / VPN", "127.0.0.1", None),
            ("bind", "Адрес сервера для запуска", "127.0.0.1", None),
            ("pid", "PID процесса TS3W.exe", "", None),
        ]
        for row, (key, label, initial, picker) in enumerate(rows):
            value = self.values[key] = tk.StringVar(value=initial)
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            ttk.Entry(form, textvariable=value).grid(row=row, column=1, sticky="ew", pady=4)
            if picker:
                ttk.Button(form, text="Обзор", command=lambda k=key, p=picker: self.pick(k, p)).grid(row=row, column=2, padx=(8, 0))
        self.player = tk.StringVar(value="one")
        ttk.Label(form, text="Игрок").grid(row=7, column=0, sticky="w", pady=4)
        ttk.Combobox(form, textvariable=self.player, values=("one", "two"), state="readonly", width=12).grid(row=7, column=1, sticky="w")
        actions = ttk.Frame(box)
        actions.pack(fill="x", pady=(14, 6))
        for label, callback in (("1. Собрать мод", self.build), ("2. Опись контента", self.make_inventory),
                                ("3. Приглашение", self.create), ("Демонстрация 0.2 без игры", self.demo)):
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=(0, 8))
        controls = ttk.Frame(box)
        controls.pack(fill="x", pady=6)
        for label, callback in (("Запустить сервер", self.server), ("Подключить игру", self.join),
                                ("Остановить всё", self.stop), ("Инструкция", self.open_readme)):
            ttk.Button(controls, text=label, command=callback).pack(side="left", padx=(0, 8))
        ttk.Label(box, text="Для игры через интернет используйте частную VPN-сеть. one — первый игрок, two — второй. Порт: TCP 37463.",
                  wraplength=850).pack(anchor="w", pady=(8, 8))
        self.status = tk.StringVar(value="Игра ещё не проверена. Начните с инструкции или сетевой демонстрации.")
        ttk.Label(box, textvariable=self.status, wraplength=850).pack(anchor="w", pady=(0, 8))
        self.log = tk.Text(box, height=13, bg="#16202a", fg="#e5edf5", font=("Consolas", 10), state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        root.after(100, self.poll)

    def pick(self, key, kind):
        path = filedialog.askdirectory() if kind == "folder" else filedialog.askopenfilename(filetypes=[("JSON", "*.json"), ("Все файлы", "*.*")])
        if path:
            self.values[key].set(path)

    def value(self, key):
        value = self.values[key].get().strip()
        if not value:
            raise ValueError("Заполните поле: " + key)
        return value

    def start(self, name, args):
        if name in self.jobs and self.jobs[name].poll() is None:
            raise ValueError("Уже запущено: " + name)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        process = subprocess.Popen([sys.executable, "-m", "sims3coop", *args], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   encoding="utf-8", errors="replace", creationflags=flags)
        self.jobs[name] = process
        self.status.set("Запущено: " + name)
        def watch():
            for line in process.stdout:
                self.messages.put("[" + name + "] " + line.rstrip())
            code = process.wait()
            process.stdout.close()
            self.messages.put(f"[{name}] Завершено, код {code}")
        threading.Thread(target=watch, daemon=True).start()

    def safely(self, callback):
        try:
            callback()
        except (OSError, ValueError) as exc:
            messagebox.showerror("Sims 3 Co-op", str(exc))

    def build(self):
        self.safely(lambda: self.start("сборка", ["build", "--game-bin", self.value("game")]))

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
        self.safely(lambda: self.start("приглашение", ["create", *self.manifest_args(), "--out", self.value("invite")]))

    def server(self):
        self.safely(lambda: self.start("сервер", ["server", "--invite", self.value("invite"), "--bind", self.value("bind")]))

    def join(self):
        self.safely(lambda: self.start("подключение", ["join", *self.manifest_args(), "--invite", self.value("invite"),
                                                     "--host", self.value("host"), "--pid", str(int(self.value("pid"))), "--player", self.player.get()]))

    def demo(self):
        self.safely(lambda: self.start("демонстрация 0.2", ["authority-demo"]))

    def poll(self):
        while True:
            try:
                text = self.messages.get_nowait()
            except queue.Empty:
                break
            self.log.configure(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
            self.status.set(text)
        self.root.after(100, self.poll)

    def stop(self):
        for process in self.jobs.values():
            if process.poll() is None:
                process.terminate()
        self.status.set("Остановлено. Мод отпустит удалённых симов в течение 3 секунд работы симулятора.")

    def close(self):
        self.stop()
        self.root.destroy()

    def open_readme(self):
        os.startfile(str(ROOT / "README.md"))


def launch():
    root = tk.Tk()
    Launcher(root)
    root.mainloop()
