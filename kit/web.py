"""The page behind both main scripts: choose a book, fill in its details, press a button.

A small web server for this computer only. The page runs the same two commands
a terminal would, one at a time, and shows how far they are.
"""

from __future__ import annotations

import atexit
import json
import mimetypes
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import numpy as np

from . import ebook, eta, reader, shelf, steps
from .languages import LANGUAGES, find
from .narrate import model_paths
from .narration import DEFAULT_VOICE
from .start import BOOKS, ROOT, one_at_a_time, release, stop_cleanly
from .steps import names_from, safe_name
from .translation import choices, chosen
from .voices import FOLDER as VOICES
from .voices import SUGGESTED, listed, sample_path

PORT = 8765
AUDIO = (".m4b", ".mp3")
SOUNDS = (*AUDIO, ".flac", ".wav")
WEBSITE = ROOT / "website"  # The reader and the theme are the same there and here.


class Refused(Exception):
    """A request that cannot be carried out, with a reason worth showing."""


# --- books --------------------------------------------------------------------

def in_books(name: str) -> Path:
    """A file of a book, in its folder inside books/, and nothing else."""
    path = shelf.find(BOOKS, name)
    if not path:
        raise Refused(f"There is no book called {name}")
    return path


def newest(files: list[Path]) -> list[Path]:
    return sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)


def books() -> list[str]:
    return [f.name for f in newest(shelf.files(BOOKS))
            if f.suffix.lower() in ebook.SUPPORTED and not f.stem.endswith(("-sample", ".part"))]


@lru_cache(maxsize=64)
def _sound(path: Path, _changed: float) -> str:
    """The audio a reader file names, if any."""
    return (reader.load(path) or {}).get("audio") or ""


def kept_files() -> list[dict]:
    """What can be used in the books folder, for the page's folders: nothing half made, and
    no sample's audio whose text has since been written anew."""
    shown = []
    for f in newest(shelf.files(BOOKS)):
        found = f.stat()
        if not found.st_size or f.name.removesuffix(reader.ENDING).removesuffix(f.suffix).endswith(".part"):
            continue
        entry = {"name": f.name, "folder": shelf.folder_of(f.name) if f.parent == BOOKS else f.parent.name,
                 "time": found.st_mtime * 1000, "size": found.st_size}
        if f.name.endswith(reader.ENDING):
            sound = _sound(f, found.st_mtime)
            entry["sound"] = sound if sound and (f.parent / sound).is_file() else ""
        elif f.suffix.lower() in SOUNDS and f.stem.endswith("-sample"):
            beside = reader.beside(f)
            if beside.is_file() and _sound(beside, beside.stat().st_mtime) != f.name:
                continue
        shown.append(entry)
    return shown


def save_upload(name: str, source, length: int) -> str:
    name = safe_name(name)
    BOOKS.mkdir(exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=BOOKS, prefix=".upload")
    try:
        with os.fdopen(handle, "wb") as file:
            while length > 0:
                chunk = source.read(min(length, 1 << 20))
                if not chunk:
                    raise Refused("The upload was cut off. Please try again")
                file.write(chunk)
                length -= len(chunk)
        new, candidate, number = Path(temporary).read_bytes(), name, 2
        while (there := shelf.find(BOOKS, candidate)) and there.read_bytes() != new:
            candidate = f"{Path(name).stem}-{number}{Path(name).suffix}"  # Never replace another book.
            number += 1
        if not there:  # The same book again keeps its folder, with all that was made of it.
            target = BOOKS / shelf.folder_of(candidate) / candidate
            target.parent.mkdir(exist_ok=True)
            os.replace(temporary, target)
            target.chmod(0o644)
            added.add(candidate)
        return candidate
    finally:
        Path(temporary).unlink(missing_ok=True)


@lru_cache(maxsize=16)
def _details(path: Path, _changed: float) -> dict:
    return steps.details(path)


added: set[str] = set()  # Copies the page has just put in the books folder, not read yet.


def details(name: str) -> dict:
    path = in_books(name)
    try:
        return _details(path, path.stat().st_mtime)
    except ebook.EbookError:
        if name in added:  # A copy of no use is not kept among the books.
            path.unlink()
            if path.parent != BOOKS and not any(path.parent.iterdir()):
                path.parent.rmdir()
        raise
    finally:
        added.discard(name)


# --- what was made already ----------------------------------------------------

# In each book's folder: what each file there was made from, so as not to make it twice.
MADE = ".made.json"
MATTERS = {"translate": ("to", "model", "names", "title", "author", "format", "sample"),
           "audiobook": ("voice", "speed", "title", "author", "format", "sample")}


def signature(book: Path, asked: dict) -> list:
    return [book.name, book.stat().st_size,
            *(str(asked.get(key) or "").strip() for key in MATTERS.get(asked.get("kind"), ()))]


def records(folder: Path) -> dict:
    try:
        found = json.loads((folder / MADE).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def note(book: Path, output: Path, asked: dict, checks: list[str] = []) -> None:
    all_of_them = records(output.parent)
    all_of_them[output.name] = {"asked": signature(book, asked), "checks": checks}
    (output.parent / MADE).write_text(json.dumps(all_of_them, ensure_ascii=False), encoding="utf-8")


def made_before(book: Path, output: Path, asked: dict) -> bool:
    """Is it there already, made with these choices? Of a file with no record (made in a
    terminal or by an earlier version) only a whole one counts: a sample is quick to make."""
    if not output.is_file():
        return False
    if asked.get("kind") == "audiobook" and asked.get("sample"):
        # Translating a sample again writes its reader file anew: the voice has to be put back.
        if (reader.load(reader.beside(output)) or {}).get("audio") != output.name:
            return False
    record = records(output.parent).get(output.name)
    return record.get("asked") == signature(book, asked) if record else not asked.get("sample")


# --- the one job --------------------------------------------------------------

# What was asked for, kept until it is done, so that a restart can carry on.
UNFINISHED = ROOT / ".cache" / "unfinished.json"

class Job:
    def __init__(self, kind: str, book: str, command: list[str], output: Path, sample: bool,
                 asked: dict, source: Path) -> None:
        self.asked, self.source, self.reused = asked, source, False
        UNFINISHED.write_text(json.dumps(asked, ensure_ascii=False), encoding="utf-8")
        self.kind, self.book, self.output, self.sample = kind, book, output, sample
        self.state, self.note, self.error = "running", "Starting", ""
        self.done, self.total = 0, 0
        self.lines: list[str] = []
        # Its own process group, so that stopping it also stops the model it started.
        separate = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
                    else {"start_new_session": True})
        self.process = subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}, **separate)
        threading.Thread(target=self._follow, daemon=True).start()

    def _follow(self) -> None:
        text = b""
        while chunk := self.process.stdout.read1(4096):
            *lines, text = re.split(rb"[\r\n]", text + chunk)  # Downloads redraw one line with \r.
            for line in lines:
                self._read(line.decode("utf-8", "replace").strip())
        self._read(text.decode("utf-8", "replace").strip())
        failed = self.process.wait()
        if self.state == "running":
            if failed or not self.output.exists():
                last = next((line for line in reversed(self.lines) if line), "It stopped without a reason")
                self.error = re.sub(r"^error: ", "", last)
                self.state = "failed"
            else:
                UNFINISHED.unlink(missing_ok=True)
                note(self.source, self.output, self.asked, self.checks())
                self.state = "done"

    def _read(self, line: str) -> None:
        if not line:
            return
        if percent := re.search(r"([\d.]+%)(?:\s+(about .+ left))?$", line):
            name = line.split("  ")[0].capitalize() if line.startswith("downloading") else self.note.split(" – ")[0]
            self.note = " · ".join(filter(None, [f"{name} – {percent[1]}", percent[2]]))
            return
        self.lines = [*self.lines[-400:], line]
        if step := re.match(r"\[\s*\d+/(\d+)\]\s*(.*)", line):
            self.done, self.total = self.done + 1, int(step[1])
            left = re.search(r"about .+ left", step[2])
            self.note = left[0].capitalize() if left else ""
        elif line.startswith(("downloading", "joining", "the model stopped")):
            self.note = line.capitalize()
        elif "passages to translate" in line:
            expected = re.search(r", (under a minute|about .+)$", line)
            self.note = "Loading the translation model" + (f" · {expected[1]} in all" if expected else "")
        elif " chapters, " in line and " -> " in line:
            expected = re.search(r", (under a minute|about .+) to make$", line)
            self.note = "Reading the first pages aloud" + (f" · {expected[1]} in all" if expected else "")

    def stop(self) -> None:
        if self.state != "running":
            return
        self.state = "stopped"
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True)
        else:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.process.wait()

    def checks(self) -> list[str]:
        return [line[7:] for line in self.lines if line.startswith("CHECK: ")]

    def report(self) -> dict:
        made = {}
        if self.state == "done":
            made = {"output": self.output.name, "folder": str(self.output.parent),
                    "read": reader.beside(self.output).name if reader.beside(self.output).exists() else "",
                    "size": self.output.stat().st_size, "summary": self.lines[-1] if self.lines else ""}
            if self.kind == "translate" and self.sample:
                made["text"] = re.sub(r"\A---\n.*?\n---\n", "", self.output.read_text(encoding="utf-8"),
                                      flags=re.DOTALL).strip()
                made["text"] = re.sub(r"(?m)^#+ ", "", made["text"])
        return {"kind": self.kind, "book": self.book, "sample": self.sample, "state": self.state,
                "note": self.note, "error": self.error, "done": self.done, "total": self.total,
                "checks": self.checks(), "reused": self.reused,
                "log": self.lines[-60:], **made}


class Already(Job):
    """A job whose result is there already: no model runs."""

    def __init__(self, kind: str, book: str, output: Path, sample: bool) -> None:
        self.kind, self.book, self.output, self.sample, self.reused = kind, book, output, sample, True
        self.state, self.note, self.error, self.done, self.total = "done", "", "", 0, 0
        self.lines = [f"CHECK: {line}" for line in records(output.parent).get(output.name, {}).get("checks", [])]


class Interrupted:
    """What an earlier run of this program left unfinished."""

    state = "interrupted"

    def __init__(self, asked: dict) -> None:
        self.asked = asked

    def stop(self) -> None:
        pass

    def report(self) -> dict:
        return {"kind": self.asked.get("kind"), "book": self.asked.get("book"),
                "sample": bool(self.asked.get("sample")), "state": self.state, "note": "", "error": "",
                "done": 0, "total": 0, "checks": [], "log": []}


def left_over() -> Interrupted | None:
    try:
        asked = json.loads(UNFINISHED.read_text(encoding="utf-8"))
        return Interrupted(asked) if in_books(str(asked["book"])) else None
    except (OSError, ValueError, KeyError, TypeError, Refused):
        return None


job: Job | Interrupted | None = None
starting = threading.Lock()


def start(asked: dict) -> None:
    global job
    with starting:
        if job and job.state == "running":
            raise Refused("Another book is being made. Wait for it, or stop it first")
        if asked.get("again"):
            before = left_over()
            if not before:
                raise Refused("There is nothing to carry on with")
            asked = before.asked
        book, sample = in_books(str(asked.get("book", ""))), bool(asked.get("sample"))
        stem = book.stem
        kind = asked.get("kind")
        if kind == "translate":
            to = find(str(asked.get("to") or "English"))
            fmt = asked.get("format") if asked.get("format") in ("epub", "docx", "md") else "epub"
            output = book.parent / f"{stem}-{LANGUAGES[to]}{'-sample.md' if sample else '.' + fmt}"
            command = ["translate.py", str(book), "--to", to]
            model = str(asked.get("model") or chosen())
            choice = next((c for c in choices() if c["name"] == model), None)
            if not choice:
                raise Refused("Choose a translation model first")
            if choice["why_not"]:
                raise Refused(f"The {model} model will not run on this computer: it {choice['why_not']}")
            command += ["--model", model]
            if names := names_from(str(asked.get("names") or "")):
                file = ROOT / ".cache" / "names.json"
                file.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
                command += ["--names", str(file)]
        elif kind == "audiobook":
            fmt = asked.get("format") if asked.get("format") in ("m4b", "mp3") else "m4b"
            output = book.parent / f"{steps.sound_name(book, sample)}.{'mp3' if sample else fmt}"
            command = ["audiobook.py", str(book), f"--voice={asked.get('voice') or DEFAULT_VOICE}",
                       "--speed", str(float(asked.get("speed") or 1))]
        else:
            raise Refused("Nothing to do")
        if output == book:
            raise Refused("The result would replace the book itself")
        for key in ("title", "author"):
            if value := " ".join(str(asked.get(key) or "").split()):
                command.append(f"--{key}={value}")
        if sample:
            command.append("--sample")
        if not asked.get("fresh") and made_before(book, output, asked):
            job = Already(kind, book.name, output, sample)
            return
        job = Job(kind, book.name, [sys.executable, *command, "-o", str(output)], output, sample, asked, book)


# --- pages --------------------------------------------------------------------

def voice_list() -> list[dict]:
    try:
        with np.load(model_paths().voices) as pack:  # Just the names: no need for the whole model.
            names = pack.files
    except (OSError, ValueError):  # Not downloaded yet; the suggested ones always exist.
        names = SUGGESTED
    blends = VOICES / "blends.txt"
    extra = blends.read_text(encoding="utf-8").split() if blends.exists() else []
    return listed([*names, *extra], lambda voice: f"/voices/{sample_path(voice).name}" if sample_path(voice).exists() else "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None:
        pass

    def _send(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: object, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _file(self, path: Path, download: bool) -> None:
        """In parts when asked: browsers need that to jump around in audio."""
        size, first, status = path.stat().st_size, 0, 200
        last = size - 1
        if asked := re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "")):
            if asked[1]:
                first, last = int(asked[1]), min(int(asked[2] or last), last)
            elif asked[2]:
                first = max(0, size - int(asked[2]))
            status = 206
            if first > last:
                return self._send(416, b"", "text/plain", Content_Range=f"bytes */{size}")
        kind = "audio/mp4" if path.suffix == ".m4b" else mimetypes.guess_type(path.name)[0]
        self.send_response(status)
        self.send_header("Content-Type", kind or "application/octet-stream")
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        with path.open("rb") as file:
            file.seek(first)
            left = last - first + 1
            while left > 0 and (chunk := file.read(min(left, 1 << 18))):
                self.wfile.write(chunk)
                left -= len(chunk)

    def _answer(self, work) -> None:
        Server.last_request = time.monotonic()
        # Other web sites must not reach this server through the user's browser.
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        if host not in ("localhost", "127.0.0.1") or (self.command == "POST" and not self.headers.get("X-Kit")):
            self.close_connection = True
            return self._json({"error": "Not allowed"}, 403)
        try:
            work()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (Refused, ebook.EbookError, ValueError, OSError) as exc:
            self.close_connection = True  # An upload may not have been read to its end.
            self._json({"error": str(exc)}, 400)

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def _get(self) -> None:
        url = urlsplit(self.path)
        ask = {key: values[0] for key, values in parse_qs(url.query).items()}
        path = unquote(url.path)
        if path == "/":
            page = (WEBSITE / "app" / "index.html").read_bytes()
            self._send(200, page, "text/html; charset=utf-8")
        elif path in ("/app", "/app/"):  # The website's address for this page.
            self._send(302, b"", "text/plain", Location="/")
        elif path == "/api/state":
            self._json({"kit": str(ROOT), "books": books(), "files": kept_files(), "languages": list(LANGUAGES), "voices": voice_list(),
                        "model": chosen(), "models": choices(), "formats": ebook.SUPPORTED, "rates": eta.rates(), "job": job.report() if job else None})
        elif path == "/reader":  # The page asks for files beside it, so its address ends in a slash.
            self._send(302, b"", "text/plain", Location=f"/reader/?{url.query}" if url.query else "/reader/")
        elif path == "/reader/":
            self._send(200, (WEBSITE / "reader" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path.startswith("/reader/demo/"):  # The reader's sample book: only the files in that folder.
            name = path.removeprefix("/reader/demo/")
            if found := next((f for f in (WEBSITE / "reader" / "demo").iterdir() if f.name == name), None):
                self._file(found, False)
            else:
                self._json({"error": "Not found"}, 404)
        elif path == "/theme.css":
            self._send(200, (WEBSITE / "theme.css").read_bytes(), "text/css; charset=utf-8")
        elif path == "/theme.js":
            self._send(200, (WEBSITE / "theme.js").read_bytes(), "text/javascript; charset=utf-8")
        elif path == "/api/job":
            self._json(job.report() if job else None)
        elif path == "/api/book":
            self._json(details(ask.get("name", "")))
        elif path.startswith("/files/"):
            file = in_books(path.removeprefix("/files/"))
            # Only audio opens in the page: a book could hold scripts.
            self._file(file, "download" in ask or file.suffix.lower() not in AUDIO)
        elif path.startswith("/voices/") and re.fullmatch(r"[\w.-]+\.mp3", name := path.removeprefix("/voices/")):
            self._file(VOICES / name, False)
        else:
            self._json({"error": "Not found"}, 404)

    def _post(self) -> None:
        global job
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if url.path == "/api/upload":
            name = parse_qs(url.query).get("name", [""])[0]
            return self._json({"book": save_upload(name, self.rfile, length)})
        asked = json.loads(self.rfile.read(length) or b"{}")
        if url.path == "/api/read":
            title, author = (" ".join(str(asked.get(k) or "").split()) for k in ("title", "author"))
            book = in_books(str(asked.get("book", "")))
            if other := str(asked.get("other") or ""):
                return self._json({"read": steps.read_pair(book, in_books(other)).name})
            return self._json({"read": steps.read_as_is(book, title, author).name})
        if url.path == "/api/start":
            start(asked)
        elif url.path == "/api/stop" and job:
            job.stop()
        elif url.path == "/api/forget" and job and job.state != "running":
            UNFINISHED.unlink(missing_ok=True)
            job = None
        self._json(job.report() if job else None)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    last_request = 0.0
    allow_reuse_address = sys.platform != "win32"  # On Windows it would let two servers share a port.


def already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as reply:
            return json.load(reply).get("kit") == str(ROOT)
    except (OSError, ValueError, AttributeError):
        return False


def show(address: str) -> None:
    remote = "SSH_CONNECTION" in os.environ
    print(f"Open {address}")
    if remote:
        port = urlsplit(address).port
        print(f"This is a remote machine. On your own computer, first run:\n"
              f"  ssh -L {port}:localhost:{port} {os.environ.get('USER', 'user')}@"
              f"{os.environ['SSH_CONNECTION'].split()[2]}")
    else:
        webbrowser.open(address)


def stay_after_disconnect() -> None:
    """On a remote machine a dropped connection must not end hours of work. Go on
    without a terminal, and end once there has been nothing to do for an hour."""
    def watch() -> None:
        while (job and job.state == "running") or time.monotonic() - Server.last_request < 3600:
            time.sleep(30)
        os._exit(0)

    def alone(*_: object) -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        nowhere = os.open(os.devnull, os.O_RDWR)
        for stream in (0, 1, 2):
            os.dup2(nowhere, stream)
        Server.last_request = time.monotonic()
        threading.Thread(target=watch, daemon=True).start()

    signal.signal(signal.SIGHUP, alone)


def serve(kind: str) -> int:
    global job
    for port in range(PORT, PORT + 20):
        address = f"http://127.0.0.1:{port}/#{kind}"
        if already_running(port):
            show(address)
            return 0
        try:
            server = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    else:
        raise OSError("no free port for the page")
    if BOOKS.is_dir():
        try:
            one_at_a_time()  # Not while a command in a terminal is making a book.
        except OSError:
            pass
        else:
            shelf.tidy(BOOKS)
            release()
    job = left_over()
    atexit.register(lambda: job and job.stop())
    stop_cleanly()
    if "SSH_CONNECTION" in os.environ and hasattr(signal, "SIGHUP"):
        stay_after_disconnect()
    show(address)
    print("Keep this window open while a book is being made. Ctrl+C ends it; what is done is kept.",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nended")
    return 0
