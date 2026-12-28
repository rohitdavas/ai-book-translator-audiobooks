"""What both main scripts do first. Only the standard library is used here."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "books"


def use_project_python() -> None:
    """Carry on in this project's own Python, whichever one started the script."""
    environment = ROOT / ".venv"
    if Path(sys.prefix).resolve() == environment.resolve():
        return
    windows = sys.platform == "win32"
    python = environment / ("Scripts/python.exe" if windows else "bin/python")
    if not python.exists():
        sys.exit(f"First run {'setup.bat' if windows else './setup.sh'} in {ROOT}")
    if windows:
        sys.exit(subprocess.call([str(python), *sys.argv]))
    os.execv(python, [str(python), *sys.argv])


def keep_awake() -> None:
    """Stop the computer from sleeping until this program ends."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except OSError:
        pass


def stop_cleanly() -> None:
    """Closing the terminal or a kill ends the program the way Ctrl+C does, so
    that whatever it started is stopped too."""
    import signal

    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name),
                          lambda *_: sys.exit("stopped; run the same command again to continue"))


_lock = None


def one_at_a_time() -> None:
    """Refuse to make two books at once: each needs the memory for itself. The
    system drops the lock when this program ends, however it ends."""
    global _lock
    path = ROOT / ".cache" / "busy.lock"
    path.parent.mkdir(exist_ok=True)
    _lock = path.open("a")
    try:
        if sys.platform == "win32":
            import msvcrt
            _lock.seek(0)
            msvcrt.locking(_lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise OSError("another book is already being made on this computer; "
                      "wait for it, or stop it first") from None


def release() -> None:
    """Give up the claim of ``one_at_a_time``."""
    global _lock
    if _lock:
        _lock.close()
        _lock = None


def check_writable(output: Path) -> None:
    """Find out now, not after hours of work, that the result cannot be saved."""
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        probe = output.with_name(f".{os.getpid()}.part")
        probe.touch()
        probe.unlink()
        if output.exists():
            with output.open("ab"):
                pass
    except OSError as exc:
        raise OSError(f"cannot save {output}: {exc.strerror or exc}") from None


def check_disk(folder: Path, needed: float, what: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise OSError(f"not enough disk space: {what} needs about {needed / 1e9:.1f} GB "
                      f"and {free / 1e9:.1f} GB is free")
