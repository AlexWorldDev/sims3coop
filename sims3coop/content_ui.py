"""Live inventory view. Worker decisions go through the launcher's Tk queue."""
import asyncio
from concurrent.futures import Future
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText

from .content_sync import ACTIONS, validate_plan, TIMEOUT


class Review:
    def __init__(self, emit, stop):
        self.emit, self.stop = emit, stop

    def show(self, kind, *args):
        if self.stop.is_set():
            raise InterruptedError()
        self.emit(("inventory", kind, *args))

    async def decide(self, kind, *args):
        future = Future()
        self.show(kind, future, *args)
        return await asyncio.wait_for(asyncio.wrap_future(future), TIMEOUT-5)


def describe(record):
    if not record:
        return "Отсутствует"
    size = record[1]
    units = f"{size/1048576:.2f} МБ" if size >= 1048576 else f"{size:,} Б"
    return units + " · " + record[2][:12]


class InventoryWindow:
    def __init__(self, parent, guest):
        win = self.win = tk.Toplevel(parent)
        win.title("Sims3Coop · Сверка файлов")
        win.geometry("990x560")
        win.minsize(760, 420)
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.guest = guest
        self.question = self.future = None
        self.folders, self.rows = {}, []
        box = ttk.Frame(win, padding=14)
        box.pack(fill="both", expand=True)
        self.title = tk.StringVar(value="Подготовка описи")
        self.status = tk.StringVar(value="Проверяю установку игры…")
        ttk.Label(box, textvariable=self.title, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(box, textvariable=self.status, wraplength=720).pack(anchor="w", pady=(3, 10))
        buttons = ttk.Frame(box)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.match = ttk.Button(buttons, text="Сопоставить файлы…", command=self.choose, state="disabled")
        if guest:
            self.match.pack(side="left")
        self.all_button = ttk.Button(buttons, text="Выбрать различия", command=self.select_all, state="disabled")
        if guest:
            self.all_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="Скрыть", command=win.withdraw).pack(side="right")
        ttk.Label(buttons, text="Размер и первые 12 знаков SHA-256").pack(side="right", padx=10)
        wrap = ttk.Frame(box)
        wrap.pack(fill="both", expand=True)
        tree = self.tree = ttk.Treeview(wrap, columns=("host", "guest", "state"), selectmode="extended")
        for key, label, width in (("#0", "Папка / файл", 325), ("host", "Хост", 196),
                                  ("guest", "Гость", 196), ("state", "Состояние", 150)):
            tree.heading(key, text=label, anchor="w")
            tree.column(key, width=width, minwidth=115, stretch=key=="#0")
        tree.tag_configure("diff", foreground="#ac1226", background="#fff0ef")
        tree.tag_configure("group", foreground="#174562", background="#e5eff7")
        tree.tag_configure("badgroup", foreground="#99091c", background="#ffdfdd")
        bar = ttk.Scrollbar(wrap, command=tree.yview)
        bottom = ttk.Scrollbar(wrap, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=bar.set, xscrollcommand=bottom.set)
        bottom.pack(side="bottom", fill="x")
        bar.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)

    def open(self):
        self.win.deiconify()
        self.win.lift()

    def clear(self):
        self.disable()
        self.tree.delete(*self.tree.get_children())
        self.folders, self.rows = {}, []
        self.count = 0

    def folder(self, label, diff=False):
        if label not in self.folders:
            self.folders[label] = self.tree.insert("", "end", text=label, open=True,
                                                   tags=("badgroup" if diff else "group",))
        return self.folders[label]

    def disable(self):
        self.future = None
        self.match.state(["disabled"])
        self.all_button.state(["disabled"])

    def finish(self):
        self.disable()
        if self.question and self.question.winfo_exists():
            self.question.destroy()
        self.question = None

    def event(self, kind, *args):
        if kind == "reset":
            self.clear()
            self.title.set("Проверяю файлы на этом ПК")
        elif kind == "file":
            label, name, size, sha = args
            if sha is None:
                self.status.set(f"Проверено {self.count} · {label} / {name}")
                return
            self.count += 1
            info = describe((name, size, sha))
            values = ("", info, "Проверен") if self.guest else (info, "", "Проверен")
            row = self.tree.insert(self.folder(label), "end", text=name, values=values)
            if self.count <= 20 or self.count % 20 == 0:
                self.tree.see(row)
        elif kind == "scanned":
            self.title.set(f"Проверено файлов · {args[0]}")
            self.status.set("Ожидаю сверки со вторым ПК…")
        elif kind == "diff":
            self.clear()
            self.rows = args[0]
            self.title.set(f"Различия между ПК · {len(self.rows)}")
            self.status.set("Выделите строки файлов с Ctrl или Shift и нажмите «Сопоставить файлы»."
                            if self.guest else "Гость выбирает файлы. Подтвердите изменения после проверки списка.")
            for i, (label, host, guest) in enumerate(self.rows):
                state = "Только у гостя" if not host else "Только у хоста" if not guest else "Различаются"
                self.tree.insert(self.folder(label, True), "end", iid="f"+str(i), text=(host or guest)[0],
                                 values=(describe(host), describe(guest), state), tags=("diff",))
            self.open()
        elif kind == "choose":
            self.future = args[0]
            self.match.state(["!disabled"])
            self.all_button.state(["!disabled"])
            self.status.set("Выберите файлы и направление. Изменения потребуют подтверждения на обоих ПК.")
            self.open()
        elif kind == "approve":
            future, rows, action, selected = args
            self.open()
            self.preview(future, action, selected)
        elif kind == "transfer":
            self.disable()
            self.title.set("Сопоставление файлов")
            self.status.set(args[0])
        elif kind == "match":
            self.disable()
            self.title.set(f"Файлы совпадают · {args[0]}")
            self.status.set("Опись подтверждена обоими ПК. Продолжаю подключение.")
            for row in self.tree.get_children():
                for child in self.tree.get_children(row):
                    values = self.tree.item(child, "values")
                    info = values[1] if self.guest else values[0]
                    self.tree.item(child, values=(info, info, "Совпадает"))
            self.win.withdraw()

    def select_all(self):
        self.tree.selection_set(["f"+str(i) for i in range(len(self.rows))])

    def choose(self):
        if not self.future or self.future.done():
            return
        selected = sorted(int(key[1:]) for key in self.tree.selection() if key.startswith("f"))
        if not selected:
            messagebox.showinfo("Сверка", "Выберите хотя бы один файл в красных строках.", parent=self.win)
            return
        self.preview(self.future, None, selected)

    def preview(self, future, proposed, selected):
        if future.done():
            return
        dlg = self.question = tk.Toplevel(self.win)
        dlg.title("Сопоставить файлы" if self.guest else "Проверка запроса от гостя")
        dlg.transient(self.win)
        dlg.grab_set()
        box = ttk.Frame(dlg, padding=14)
        box.pack(fill="both", expand=True)
        options = dict(ACTIONS)
        options["drop_host"] = "Удалить у хоста с резервной копией"
        options["drop_guest"] = "Удалить у гостя с резервной копией"
        choice = tk.StringVar(value=proposed or "")
        if proposed:
            ttk.Label(box, text=options[proposed], font=("Segoe UI", 12, "bold")).pack(anchor="w")
        else:
            for action, label in options.items():
                ttk.Radiobutton(box, text=label, variable=choice, value=action).pack(anchor="w")
        ttk.Label(box, text=f"Выбрано файлов · {len(selected)}").pack(anchor="w", pady=6)
        files = ScrolledText(box, width=80, height=10, wrap="word", font=("Consolas", 9))
        files.pack(fill="both", expand=True)
        for i in selected:
            label, host, guest = self.rows[i]
            files.insert("end", f"{label} / {(host or guest)[0]}\n  Хост · {describe(host)}   Гость · {describe(guest)}\n")
        files.configure(state="disabled")
        ttk.Label(box, wraplength=575, text="Закройте игру. Перед заменой или удалением лаунчер сохранит старый файл в file-backups. "
                  "Изменение файлов игры может нарушить её запуск. Принимайте моды и программы только с доверенного ПК.").pack(anchor="w", pady=8)
        buttons = ttk.Frame(box)
        buttons.pack(fill="x")

        def finish(accept):
            if accept and not future.done():
                try:
                    validate_plan(self.rows, choice.get(), selected)
                except ValueError as exc:
                    messagebox.showerror("Выберите допустимое действие", str(exc), parent=dlg)
                    return
            if not future.done() and (accept or proposed):
                future.set_result(accept if proposed else (choice.get(), selected))
                self.disable()
                self.status.set("Ожидаю подтверждения хоста…" if self.guest else "Решение отправлено.")
            dlg.destroy()
            self.question = None

        dlg.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        ttk.Button(buttons, text="Отмена", command=lambda: finish(False)).pack(side="right", padx=4)
        ttk.Button(buttons, text="Отправить запрос" if self.guest else "Подтвердить",
                   command=lambda: finish(True)).pack(side="right")
