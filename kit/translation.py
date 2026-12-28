"""Tencent's Hy-MT3 translation model, run on this machine by llama.cpp, and the
work of cutting a book into passages for it and checking what comes back."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Generator
from pathlib import Path

from . import eta
from .languages import LANGUAGES, OTHER_SCRIPTS
from .narrate import cache_dir
from .narrate.config import models_dir, total_memory
from .start import check_disk

HOME = cache_dir() / "translate"  # The program and the finished passages.
WEIGHTS = models_dir("translate")
HF = "https://huggingface.co"
TENCENT = f"{HF}/tencent/Hy-MT3"
MODELS = {  # name: (address, sha256), lightest first
    "1.8b": (f"{TENCENT}-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf",
             "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8"),
    "7b": (f"{HF}/Xylolabs/Hy-MT3-7B-GGUF/resolve/main/Hy-MT3-7B-IQ4_XS.gguf",
           "410bce4f92b0bc386f175d2e4a2b56145b25baf2ba7b4a73243a1a3e062c608c"),
    "7b-q8": (f"{TENCENT}-7B-GGUF/resolve/main/Hy-MT3-7B-Q8_0.gguf",
              "f116ef733c802630375183ba5f6c8f92506f2d354ed708f5b2b9efb7cf621849"),
    "30b": (f"{TENCENT}-30B-A3B-GGUF/resolve/main/Hy-MT3-30B-A3B-Q4_K_M.gguf",
            "6e301af0e6d374ff16953dd61665c53e2993ef0b439e2d5ee28f1b6f6570bfea"),
}
BUILDS = "https://github.com/ggml-org/llama.cpp/releases/download/b13721/"
LLAMA_COMMIT = "9835ebd03ce75497e8c6ab04397d1ef4a5c47ebe"  # The same version, for setup.sh to compile.
LLAMA = {  # llama.cpp for each kind of machine
    "mac": [("llama-b13721-bin-macos-arm64.tar.gz",
             "0eda63d9a9d1753cde83c7441f32f4dab3d63b7834a1c58cfa5655a7eebfeb3b")],
    "cuda13": [("llama-b13721-bin-win-cuda-13.5-x64.zip",
                "1ab73f4919e2be50c0320828f8dac306c2c67a162072c9e6bbbc8a147ff14050"),
               ("cudart-llama-bin-win-cuda-13.5-x64.zip",
                "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba")],
    "cuda12": [("llama-b13721-bin-win-cuda-12.4-x64.zip",
                "c68e38aee54703a93b327d2bccf7b2ca6cb10218a5f003310459ff83c7f1fa45"),
               ("cudart-llama-bin-win-cuda-12.4-x64.zip",
                "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6")],
    "vulkan": [("llama-b13721-bin-win-vulkan-x64.zip",
                "3f70ff3e095674ff18579206c09eaf1a19f662b59fdea535fca6d7a589bdc2f5")],
    "linux-cuda13": [("llama-b13721-bin-ubuntu-cuda-13.5-x64.tar.gz",
                      "511b671f876c6c63d48c0bc786d9b5cccf2b87c937c950600b253c964ad9f174"),
                     ("cudart-llama-b13721-bin-ubuntu-cuda-13.5-x64.tar.gz",
                      "1f5dc14b76b390b1107ac2aa96e6e28cd64bff4d4ab9c69e87609f08608259b0")],
    "linux-cuda12": [("llama-b13721-bin-ubuntu-cuda-12.8-x64.tar.gz",
                      "e83d6a49e4b885151b1c6c144d679e3362d7cc3992bb914f928811daf39ec141"),
                     ("cudart-llama-b13721-bin-ubuntu-cuda-12.8-x64.tar.gz",
                      "1560b5b2f0e1976298a4f4309a79e0d73ab7ca4ee5618e7dd9caed03641f330a")],
    "linux-cpu": [("llama-b13721-bin-ubuntu-x64.tar.gz",
                   "c88b424a2f51751706c078811b5927c11c2d7d22b720678470d06caf86cad8ac")],
}

SIZES = {"1.8b": 1_908_528_448, "7b": 4_167_995_552, "7b-q8": 8_725_748_608, "30b": 19_502_694_048}
ABOUT = {"1.8b": "Light and quick. Understandable, with some mistakes",
         "7b": "Reads better than the light one, made smaller to fit",
         "7b-q8": "The same as 7b, less squeezed",
         "30b": "The best of the four"}
CARD = {"1.8b": 0, "7b": 7.5, "7b-q8": 11, "30b": 22}  # GB on an NVIDIA card. Some 24 GB cards report 22.5.
PROGRAM = {"mac": 17_924_526, "vulkan": 31_191_694, "cuda12": 783_846_784, "cuda13": 656_130_865,
           "linux-cpu": 24_831_642, "linux-cuda12": 838_793_361, "linux-cuda13": 671_717_965}  # Bytes, of LLAMA.
NEEDS = {"1.8b": 3, "7b": 6.5, "7b-q8": 11, "30b": 22}  # GB free before starting, with a little to spare.
PASSAGE = 1800  # Bytes of source per request: enough context, little to redo.
FOREIGN = re.compile(r"[\u0400-\u04ff\u0590-\u06ff\u0900-\u097f\u0e00-\u0e7f"
                     r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


class TranslateError(Exception):
    pass


# --- this machine --------------------------------------------------------------

def nvidia() -> tuple[float, float]:
    """Graphics memory in GB and the newest CUDA the driver runs; zeros if none."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return 0, 0
    def ask(*args: str) -> str:
        return subprocess.run([tool, *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout
    sizes = re.findall(r"\d+", ask("--query-gpu=memory.total", "--format=csv,noheader,nounits"))
    cuda = re.search(r"CUDA[^:|]*Version:\s*([\d.]+)", ask())
    return max(map(int, sizes), default=0) / 1024, float(cuda[1]) if cuda else 0


def model_file(name: str) -> Path:
    return WEIGHTS / MODELS[name][0].rsplit("/", 1)[1]


def best_model() -> str:
    """The one to suggest: the heaviest that fits an NVIDIA card, the light one anywhere else."""
    memory, _ = nvidia()
    # 22, because some 24 GB cards report 22.5.
    return "30b" if memory >= 22 else "7b-q8" if memory >= 11 else "7b" if memory >= 7.5 else "1.8b"


def choices() -> list[dict]:
    """Every model, with what someone needs to know before downloading it: what it is,
    how big, from where, to where, and whether this computer can run it."""
    card, _ = nvidia()
    memory = total_memory() / 1024 ** 3
    free = shutil.disk_usage(next(p for p in (WEIGHTS, *WEIGHTS.parents) if p.exists())).free
    build = llama_build()
    program = 0 if (HOME / f"llama-{build}").exists() else PROGRAM[build]
    found = []
    for name, (address, sha256) in MODELS.items():
        file = model_file(name)
        here = file.exists()
        started = file.with_name(file.name + ".part")
        left = 0 if here else SIZES[name] - (started.stat().st_size if started.exists() else 0)
        why = ""
        if sys.platform == "darwin":  # Shared with everything else that is open.
            if memory / 2 < NEEDS[name]:
                why = f"needs a Mac with about {NEEDS[name] * 2:.0f} GB of memory; this one has {memory:.0f} GB"
        elif CARD[name] > card:
            why = (f"needs an NVIDIA card with about {CARD[name] + .5:.0f} GB; "
                   + (f"this one has {card:.0f} GB" if card else "none was found"))
        elif not card and memory < NEEDS[name] * 1.5:
            why = f"needs about {NEEDS[name] * 1.5:.0f} GB of memory; this computer has {memory:.0f} GB"
        if not why and not here and free < left + program * 3 + 5e8:  # The program is unpacked too.
            why = f"needs {(left + program * 3 + 5e8) / 1e9:.1f} GB of free disk; there is {free / 1e9:.1f} GB"
        found.append({"name": name, "label": name.upper(), "about": ABOUT[name], "size": SIZES[name], "here": here, "why_not": why,
                      "program": program, "program_from": "github.com/ggml-org/llama.cpp",
                      "kept": f"Saved as {file}. To remove it, delete that file.", "file": str(file), "sha256": sha256,
                      "page": address.split("/resolve/")[0], "suggested": name == best_model()})
    return found


def chosen() -> str:
    """The heaviest model that is here and runs on this computer, or nothing."""
    return next((c["name"] for c in reversed(choices()) if c["here"] and not c["why_not"]), "")


def explain() -> str:
    """The choices in words, for the terminal."""
    lines = ["No translation model is on this computer yet. Choose one, and it is downloaded once:", ""]
    for c in choices():
        lines.append(f"  --model {c['name']:<6} {c['size'] / 1e9:5.1f} GB  {c['about']}"
                     + (" (suggested)" if c["suggested"] and not c["why_not"] else ""))
        lines.append(f"  {'':<22}   " + (f"Not on this computer: {c['why_not']}" if c["why_not"] else f"from {c['page']}"))
    if c["program"]:
        lines.append(f"\nThe program that runs it comes too: {c['program'] / 1e6:.0f} MB from {BUILDS}")
    return "\n".join([*lines, f"\nSaved in {WEIGHTS}"])


def check_choice(name: str) -> None:
    choice = next(c for c in choices() if c["name"] == name)
    if choice["why_not"]:
        raise TranslateError(f"the {name} model will not run here: it {choice['why_not']}")
    if not choice["here"]:
        print(f"The {name} model is {choice['size'] / 1e9:.1f} GB, from {choice['page']}\n"
              f"It is saved as {choice['file']}", flush=True)


def llama_build() -> str:
    if sys.platform == "darwin":
        return "mac"
    memory, cuda = nvidia()
    kind = "cuda13" if cuda >= 13.5 else "cuda12"
    if sys.platform == "win32":
        return kind if memory else "vulkan"
    return f"linux-{kind if memory else 'cpu'}"


def devices(server: Path) -> str:
    """The graphics cards llama.cpp can use, as it lists them."""
    return subprocess.run([str(server), "--list-devices"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


# --- model --------------------------------------------------------------------

def digest_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 22):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(address: str, sha256: str, target: Path) -> Path:
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    have = lambda: part.stat().st_size if part.exists() else 0  # noqa: E731
    headers = subprocess.run(["curl", "-sfIL", "--connect-timeout", "30", address],
                             capture_output=True, text=True).stdout
    total = int((re.findall(r"(?im)^content-length:\s*(\d+)", headers) or [0])[-1])
    check_disk(target.parent, total - have() + 5e8, f"downloading {target.name}")
    print(f"downloading {target.name}", flush=True)
    for attempt in range(6):  # Each one carries on where the last was cut off.
        if total and have() >= total:
            break
        if _curl(["-C", "-", "-o", str(part), address], have, total) == 0:
            break
        time.sleep(5 * attempt)
    else:
        raise TranslateError(f"download failed; run it again to continue from here: {address}")
    if digest_of(part) != sha256:
        part.unlink()
        raise TranslateError(f"{target.name} arrived damaged; run it again to download it afresh")
    return part.replace(target)


def _curl(arguments: list[str], have, total: int) -> int:
    """One download by curl, saying every second how far it is and how long it will take."""
    coming = eta.Download()
    process = subprocess.Popen(["curl", "-fsSL", "--connect-timeout", "30",
                                "--speed-limit", "1000", "--speed-time", "60", *arguments])
    try:
        while True:
            if total:
                print(f"\r  {coming.line(have(), total):<40}", end="", flush=True)
            try:
                return process.wait(1)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.kill()
        print(f"\r  {coming.line(have(), total):<40}" if total else "", flush=True)


def check_memory(name: str) -> None:
    """Refuse to start rather than drag the whole Mac into swapping."""
    if sys.platform != "darwin":
        return
    def sysctl(key: str) -> int:
        return int(subprocess.check_output(["sysctl", "-n", key]))
    free = sysctl("hw.memsize") / 1e9 * sysctl("kern.memorystatus_level") / 100
    if free < NEEDS[name]:
        raise TranslateError(f"only {free:.1f} GB of memory is free and the {name} model needs about "
                             f"{NEEDS[name]} GB. Close some apps"
                             + (", or use --model 1.8b" if name != "1.8b" else ""))


def find_server() -> Path:
    """llama.cpp for this machine. Each kind has its own folder, so the project
    can be copied from a Mac to Windows or Linux as it is."""
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    build = llama_build()
    folder = HOME / f"llama-{build}"
    if not folder.exists():
        partial = HOME / f"llama-{build}.part"
        shutil.rmtree(partial, ignore_errors=True)
        for archive, sha256 in LLAMA[build]:
            packed = fetch(BUILDS + archive, sha256, HOME / archive)
            shutil.unpack_archive(packed, partial / "llama")
            packed.unlink()
        server = next(partial.rglob(name))
        for library in partial.rglob("libcu*.so*"):  # Linux looks for these beside the program.
            library.replace(server.with_name(library.name))
        partial.replace(folder)
    return next(folder.rglob(name))


def stop_leftover() -> None:
    """End a model still running because an earlier run was killed outright. It
    would hold on to the memory this one needs."""
    note = HOME / "server.pid"
    try:
        pid = int(note.read_text())
    except (OSError, ValueError):
        return
    look = (["tasklist", "/FI", f"PID eq {pid}", "/NH"] if sys.platform == "win32"
            else ["ps", "-p", str(pid), "-o", "command="])
    if "llama-server" in subprocess.run(look, capture_output=True, text=True, errors="replace").stdout:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        else:
            os.kill(pid, signal.SIGKILL)
        time.sleep(2)  # For the memory to come back.
    note.unlink(missing_ok=True)


class Model:
    """llama.cpp's server, on this machine only, for as long as the block lasts.

    If it dies on the way it is started again."""

    process = log = None

    def __init__(self, name: str) -> None:
        self.name = name
        self.file = fetch(*MODELS[name], model_file(name))
        self.server = find_server()
        self.failures = 0

    def __enter__(self) -> Model:
        stop_leftover()
        check_memory(self.name)
        try:
            return self._start()
        except BaseException:  # Also when told to stop while it is loading.
            self.__exit__()
            raise

    def _start(self) -> Model:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.log = (HOME / "server.log").open("w")
        # No prompt cache: it may take 8 GB, and passages share no prompt.
        self.process = subprocess.Popen(
            [str(self.server), "-m", str(self.file), "--host", "127.0.0.1", "--port", str(self.port),
             "-c", "4096", "-np", "1", "-ngl", "99", "-ub", "256", "--cache-ram", "0", "--no-webui"],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log)
        (HOME / "server.pid").write_text(str(self.process.pid))
        for _ in range(1800):  # 15 minutes: 19 GB from a slow disk.
            if self.process.poll() is not None:
                break
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2)
                return self
            except OSError:
                time.sleep(0.5)
        raise TranslateError(f"the model did not start; see {HOME / 'server.log'}")

    def __exit__(self, *_: object) -> None:
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(20)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            (HOME / "server.pid").unlink(missing_ok=True)
        if self.log:
            self.log.close()

    def ask(self, prompt: str, seed: int, limit: int) -> tuple[str, bool]:
        """The reply, and whether it ended by itself. Empty if it kept failing."""
        for attempt in range(3):
            try:
                answer = self._ask(prompt, seed, limit)
                self.failures = 0
                return answer
            except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
                if isinstance(exc, urllib.error.HTTPError) and self.process.poll() is None:
                    break  # It is running but will not take this passage.
                print(f"  the model stopped ({exc}); starting it again", flush=True)
                self.__exit__()
                time.sleep(2 + 10 * attempt)
                self.__enter__()
        self.failures += 1
        if self.failures >= 4:  # Not one odd passage: something is wrong with the machine.
            raise TranslateError(f"the model keeps failing; see {HOME / 'server.log'}. What is "
                                 "translated so far is kept: run the same command again to continue")
        return "", False

    def _ask(self, prompt: str, seed: int, limit: int) -> tuple[str, bool]:
        body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": limit, "seed": seed,
                **tuning(self.name)}
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions", json.dumps(body).encode(),
            {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=900) as reply:
            choice = json.load(reply)["choices"][0]
        return (choice["message"]["content"] or "").strip(), choice["finish_reason"] == "stop"


def tuning(name: str) -> dict:
    """Tencent's own settings; the 30B is meant to run without the narrower ones."""
    return {"temperature": 0.7, **({"top_p": 1.0, "top_k": 0, "repeat_penalty": 1.0} if name == "30b"
                                   else {"top_p": 0.6, "top_k": 20, "repeat_penalty": 1.05})}


# --- text ---------------------------------------------------------------------

def size(text: str) -> int:
    return len(text.encode())


def split_long(paragraph: str) -> list[str]:
    """Cut an over-long paragraph between sentences, or failing that between
    words, or anywhere: Thai has neither."""
    if size(paragraph) <= PASSAGE:
        return [paragraph]
    sentences = []
    for sentence in re.split(r"(?<=[.!?…։؟۔।॥။។።])(?=\s)|(?<=[。！？།])", paragraph):
        while size(sentence) > PASSAGE:
            most = len(sentence.encode()[:PASSAGE].decode(errors="ignore"))
            cut = max(sentence.rfind(mark, most // 2, most) for mark in " ,;、，；") + 1 or most
            sentences.append(sentence[:cut])
            sentence = sentence[cut:]
        sentences.append(sentence)
    parts = [""]
    for sentence in sentences:
        if parts[-1] and size(parts[-1] + sentence) > PASSAGE:
            parts.append("")
        parts[-1] += sentence
    return [p.strip() for p in parts if p.strip()]


def passages(markdown: str) -> list[list[str]]:
    """Paragraphs grouped into requests. Headings stand alone."""
    groups: list[list[str]] = []
    room = 0
    # A heading is a block of its own even with its text right underneath.
    markdown = re.sub(r"(?m)^(#{1,6} .*)$", r"\n\1\n", markdown.strip())
    for block in re.split(r"\n\s*\n", markdown):
        block = block.strip()
        if not block:
            continue
        if block.startswith("#") or not re.search(r"[^\W\d_]", block):
            groups.append([block])
            room = 0
            continue
        for piece in split_long(block):
            if size(piece) > room:
                groups.append([])
                room = PASSAGE
            groups[-1].append(piece)
            room -= size(piece)
    return groups


def request_for(text: str, names: dict[str, str], before: str = "", to: str = "English") -> str:
    used = [f"{a} translates to {b}" for a, b in names.items() if a in text]
    known = "Reference the following translations:\n" + "\n".join(used) + "\n\n" if used else ""
    if before:  # Otherwise "the sixth", of bottles just mentioned, becomes "six o'clock".
        known = f"[Background Information]\nThe text just before this one:\n{before}\n\n{known}"
    return (f"{known}Translate the following text into {to}. Note that you must ONLY output the "
            f"translated result without any additional explanation:\n\n{text}")


def problem(source: list[str], result: str, finished: bool, to: str = "English") -> str:
    if not result:
        return "it could not be translated and was left as it is"
    if not finished:
        return "it ran on without ending"
    other_letters = LANGUAGES[to] in OTHER_SCRIPTS
    whole = "\n\n".join(source)
    if (len(FOREIGN.findall(result)) > 0.02 * len(result) and not other_letters
            or result == whole and size(whole) > 200):
        return "part of it was not translated"
    if len(source) > 1 and len(re.split(r"\n\s*\n", result)) != len(source):
        return "paragraphs were merged, split or lost"
    if len(source) == 1 and size(source[0]) > 200 and size(result) < (0.2 if other_letters else 0.35) * size(source[0]):
        return "much of it is missing"
    return ""


def conversation(source: list[str], names: dict[str, str], before: str = "", to: str = "English"
                 ) -> Generator[tuple[str, int, int], tuple[str, bool], tuple[str, str]]:
    """What to ask the model for one passage: yields (request, seed, longest answer), takes
    (answer, whether it ended by itself), and returns the translation and what still looks
    wrong with it (usually nothing). Written this way because in a web page the model answers later."""
    mark, text = "", "\n\n".join(source)
    if not re.search(r"[^\W\d_]", text):
        return text, ""
    if heading := re.match(r"(#+)\s+(.*)", text, re.DOTALL):
        mark, text = heading[1] + " ", heading[2]
    limit = min(2400, 200 + size(text))
    for seed in (1, 2):
        result, finished = yield request_for(text, names, before, to), seed, limit
        if mark:
            result = " ".join(result.split()).lstrip("# ")
        else:  # Text that came back as a heading would become a chapter.
            result = re.sub(r"(?m)^#+\s+", "", result)
        wrong = problem(source, result, finished, to)
        if not wrong:
            return mark + result, ""
    if len(source) == 1:
        return mark + (result or text), wrong  # Better untranslated than missing.
    parts = []
    for earlier, paragraph in zip([before, *source], source):
        parts.append((yield from conversation([paragraph], names, earlier, to)))
    return "\n\n".join(p[0] for p in parts), "; ".join(dict.fromkeys(p[1] for p in parts if p[1]))


def translate(model: Model, source: list[str], names: dict[str, str],
              before: str = "", to: str = "English") -> tuple[str, str]:
    talk = conversation(source, names, before, to)
    try:
        question = next(talk)
        while True:
            question = talk.send(model.ask(*question))
    except StopIteration as end:
        return end.value


def key_of(job: tuple[list[str], str], names: dict[str, str], to: str) -> str:
    """What a finished passage is kept under."""
    request = request_for("\n\n".join(job[0]), names, job[1], to)
    return hashlib.sha256(request.encode()).hexdigest()[:24]


def worth_keeping(doubt: str) -> bool:
    """A passage the model refused is worth another try next time."""
    return "left as it is" not in doubt


def translate_all(jobs: list[tuple[list[str], str]], names: dict[str, str], to: str,
                  model_name: str) -> list[list[str]]:
    """[translation, doubt] for each (passage, text before it).

    One line is saved per finished passage, so a stopped run carries on from there.
    """
    done_file = HOME / "done" / f"{model_name}.jsonl"
    done_file.parent.mkdir(parents=True, exist_ok=True)
    done: dict[str, list[str]] = {}
    if done_file.exists():
        for line in done_file.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                key, text, doubt = json.loads(line)
                done[key] = [text, doubt]
            except (ValueError, TypeError):
                pass  # The line being written when the run was stopped.

    keys = [key_of(job, names, to) for job in jobs]
    todo = {key: job for key, job in zip(keys, jobs) if key not in done}
    total, finished = sum(size("".join(g)) for g, _ in todo.values()), 0
    speed = f"translate:{model_name}"  # What this computer was measured under.
    expected = eta.estimate(speed, total)
    print(f"{len(todo)} of {len(jobs)} passages to translate into {to} with the {model_name} model"
          + (f", {eta.words(expected)}" if expected and todo else ""), flush=True)
    if todo:
        with Model(model_name) as model, done_file.open("a", encoding="utf-8") as record:
            record.write("\n")
            started = time.time()
            for number, (key, job) in enumerate(todo.items(), 1):
                done[key] = list(translate(model, job[0], names, job[1], to))
                if worth_keeping(done[key][1]):
                    record.write(json.dumps([key, *done[key]], ensure_ascii=False) + "\n")
                    record.flush()
                    os.fsync(record.fileno())  # Kept even if the power goes.
                finished += size("".join(job[0]))
                took = time.time() - started
                eta.record(speed, finished, took)
                note = ("" if finished <= PASSAGE or number == len(todo) else
                        f"  {eta.left(took / finished * (total - finished))}")
                print(f"  [{number}/{len(todo)}]{note}", flush=True)
    return [done[key] for key in keys]
