"""Windows entry point for the single-file launcher and its background jobs."""
import os
import subprocess
import sys

from sims3coop.cli import main
from sims3coop.paths import RESOURCES, WORKSPACE, worker_command


def redirect_pipes():
    # A windowed Windows bootloader may leave Python streams unset even
    # when Popen explicitly provided pipe handles. Duplicate only those pipes.
    import ctypes
    from ctypes import wintypes
    import msvcrt
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.GetStdHandle.argtypes = [wintypes.DWORD]
    api.GetStdHandle.restype = wintypes.HANDLE
    api.GetFileType.argtypes = [wintypes.HANDLE]
    api.GetCurrentProcess.restype = wintypes.HANDLE
    api.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                   ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    process = api.GetCurrentProcess()
    for name, kind in (("stdin", -10), ("stdout", -11), ("stderr", -12)):
        handle = api.GetStdHandle(kind)
        if not handle or api.GetFileType(handle) != 3:
            continue
        copy = wintypes.HANDLE()
        if not api.DuplicateHandle(process, handle, process, ctypes.byref(copy), 0, False, 2):
            raise ctypes.WinError(ctypes.get_last_error())
        reading = name == "stdin"
        fd = msvcrt.open_osfhandle(copy.value, os.O_BINARY | (os.O_RDONLY if reading else os.O_WRONLY))
        setattr(sys, name, os.fdopen(fd, "r" if reading else "w", encoding="utf-8", buffering=1))


def entry():
    if len(sys.argv) == 1:
        return main(["launcher"])
    redirect_pipes()
    if sys.argv[1:] == ["--self-test"]:
        from sims3coop.launcher import tk
        import tkinter.scrolledtext
        tk.Tcl().eval("info patchlevel")
        for path in ("docs/first-session.md", "kit/hashes.json", "mod/Resource.cfg"):
            if not (RESOURCES / path).is_file():
                raise FileNotFoundError(path)
        # Exercise the same frozen parent -> child call used by every button.
        result = subprocess.run(worker_command(["authority-demo"]), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=90)
        if sys.stdout:
            print(result.stdout)
        return result.returncode or int("PASS:" not in result.stdout)
    if len(sys.argv) < 3 or sys.argv[1] != "--worker":
        return 2
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    os.chdir(WORKSPACE)
    return main(sys.argv[2:])


if __name__ == "__main__":
    try:
        raise SystemExit(entry())
    except Exception:
        if len(sys.argv) == 1:
            raise
        if sys.stderr:
            import traceback
            traceback.print_exc()
        raise SystemExit(1)
