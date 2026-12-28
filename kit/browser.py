"""The kit inside a web page. These same files run there, in Python for browsers (Pyodide),
started by ``website/app/python.js``. The models are not here: the page asks for one passage
or one piece of text at a time, gets the answer from a model, and hands it back.

Everything goes in and out as JSON, through :func:`call`. A book is a file in ``BOOKS``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import ebook, m4b, reader, steps
from .languages import LANGUAGES, find
from .narrate import NarrateError, Settings, build_lexicon
from .narrate.config import SAMPLE_RATE
from .narrate.document import Document
from .narrate.pipeline import lay_out, prepare_chapter, split_parts
from .narrate.timing import sentence_starts, sentences
from .narration import DEFAULT_VOICE, chapters_of, english_for, first_words
from .translation import MODELS, TranslateError, conversation, key_of, tuning, worth_keeping
from .voices import GRADES, listed

BOOKS = Path("/books")
# In the kit these go through pandoc, a program that is not in the page.
READS = tuple(kind for kind in ebook.SUPPORTED if kind not in ebook.PANDOC or kind in ebook.WITHOUT_PANDOC)
TENCENT = "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF"
# Fixed to one version, so that what was tried is what people get.
TRANSLATOR = {"name": "1.8b", "label": "1.8B", "size": 1_348_432_160, "page": TENCENT,
              "address": f"{TENCENT}/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q4_K_M.gguf",
              "about": "Light and quick. Understandable, with some mistakes"}
VOICE = "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX"
RECORDED = {"af_heart", "af_bella", "bf_emma", "bm_george"}  # In website/audio.
AT_A_TIME = 280  # Sounds. Longer pieces take a graphics chip that is not strong much more memory and time.
PER_LETTER = 1.15  # Sounds the voice model counts for each letter; the page halves what is still too long.

_now: dict = {}


def library() -> dict:
    """What the page needs before any Python is loaded; ``kit/site.py`` writes it to a file."""
    sample = lambda voice: f"../audio/kokoro-{voice.replace('_', '-')}.mp3" if voice in RECORDED else ""  # noqa: E731
    return {"formats": READS, "languages": list(LANGUAGES), "codes": list(LANGUAGES.values()),
            "voices": listed([v for v in GRADES if v[0] in "ab"], sample),
            "translator": {**TRANSLATOR, "settings": tuning("1.8b")}, "voice": VOICE,
            "heavier": [name for name in MODELS if name != "1.8b"]}


def safe_name(name: str) -> str:
    name = steps.safe_name(name)
    if Path(name).suffix.lower() not in READS:
        raise ebook.EbookError("This page cannot read this kind of file; the kit on your computer can. Here, use EPUB, Kindle, PDF, Word or text")
    return name


def details(name: str) -> dict:
    return steps.details(BOOKS / name)


def read_as_is(asked: dict) -> dict:
    title, author = (asked.get("title") or "").strip(), (asked.get("author") or "").strip()
    if asked.get("other"):
        return {"read": steps.read_pair(BOOKS / asked["book"], BOOKS / asked["other"]).name}
    return {"read": steps.read_as_is(BOOKS / asked["book"], title, author).name}


# --- translating -----------------------------------------------------------------

def plan_translation(asked: dict) -> dict:
    """The passages, each with the name its translation is kept under."""
    path, sample = BOOKS / asked["book"], bool(asked.get("sample"))
    to, title = find(asked.get("to") or "English"), (asked.get("title") or "").strip()
    kind = asked.get("format") if asked.get("format") in ("epub", "md") else "epub"
    plan = steps.plan_translation(ebook.load(path), to, sample, title)
    names = steps.names_from(asked.get("names") or "")
    _now.clear()
    _now.update(plan=plan, to=to, names=names, sample=sample, author=(asked.get("author") or "").strip(),
                title=title or path.stem.replace("_", " "),
                output=BOOKS / f"{path.stem}-{LANGUAGES[to]}{'-sample.md' if sample else '.' + kind}")
    return {"output": _now["output"].name, "passages": [{"key": f"1.8b-q4:{key_of(job, names, to)}", "size": steps.size("".join(job[0]))}
                         for job in plan.jobs]}


def _said(step) -> dict:
    try:
        request, seed, limit = step()
        return {"ask": request, "seed": seed, "limit": limit}
    except StopIteration as end:
        text, doubt = end.value
        return {"text": text, "doubt": doubt, "keep": worth_keeping(doubt)}


def passage(number: int) -> dict:
    """Either something to ask the model, or the finished passage."""
    source, before = _now["plan"].jobs[number]
    _now["talk"] = conversation(source, _now["names"], before, _now["to"])
    return _said(lambda: next(_now["talk"]))


def answer(text: str, finished: bool) -> dict:
    return _said(lambda: _now["talk"].send((text.strip(), finished)))


def finish_translation(results: list[list[str]]) -> dict:
    output = _now["output"]
    _, beside = steps.save_translation(output, _now["plan"], results, _now["to"], _now["title"],
                                       _now["author"])
    return {"output": output.name, "read": beside.name, "checks": steps.doubts(results),
            "text": "\n\n".join(text.lstrip("# ") for text, _ in results) if _now["sample"] else ""}


# --- reading aloud -----------------------------------------------------------------

def plan_sound(asked: dict) -> dict:
    """Parts of about three minutes, each made of pieces the voice model can say in one go."""
    path, sample = BOOKS / asked["book"], bool(asked.get("sample"))
    book = ebook.load(path)
    if steps.is_english(book.markdown) is False:
        raise ebook.EbookError("this book is not in English; translate it first")
    title = (asked.get("title") or "").strip() or book.title or path.stem
    document, _ = chapters_of(book, title)
    whole = Document(document.everything)
    # A translation's sample is read whole: the reader shows the same text with the voice.
    if sample and not path.stem.endswith("-sample"):
        document = first_words(document, 150)
        whole = Document(document.chapters)  # The reader shows what the sample holds.
    voice = asked.get("voice") or DEFAULT_VOICE
    settings = Settings(voice=voice, language=english_for(voice), speed=float(asked.get("speed") or 1),
                        max_tokens=AT_A_TIME, workers=1)
    lexicon = build_lexicon((), include_default=True)
    prepared = [prepare_chapter(c, settings, lexicon, measure=lambda t: int(len(t) * PER_LETTER)) for c in document]
    prepared = [p for p in prepared if not p.is_empty]
    if not prepared:
        raise ebook.EbookError("no readable text found")
    parts = split_parts(prepared, settings, Path("browser"))
    _now.clear()
    _now.update(book=book, whole=whole, prepared=prepared, parts=parts, title=title, sample=sample, path=path,
                author=(asked.get("author") or "").strip() or book.author or "",
                output=BOOKS / f"{steps.sound_name(path, sample)}.m4b")
    return {"output": _now["output"].name, "rate": SAMPLE_RATE, "gap": settings.pauses.chapter,
            "parts": [{"key": part.path.stem, "title": part.title, "chapter": part.chapter, "size": part.size,
                       "items": part.items} for part in parts]}


def starts(text: str, samples) -> list[float]:
    """When each sentence of a spoken piece begins."""
    return sentence_starts(np.asarray(samples, dtype=np.float32), sentences(text), SAMPLE_RATE)


def finish_sound(codec: str, config: list[int], frame: int, rate: int, gap: int,
                 parts: list[dict]) -> dict:
    """The start of the audiobook's file, and the file for the reader. ``parts`` are
    {sizes: bytes of each encoded frame, starts: per piece}; ``gap`` is the frames of silence
    between chapters, whose sizes the page has put into the part before."""
    length = frame * SAMPLE_RATE // rate  # Opus always counts in 48,000ths of a second.
    lengths = [(len(part["sizes"]) - (gap if part["silence"] else 0)) * length for part in parts]
    spoken, chapters = lay_out(_now["prepared"], _now["parts"], lengths, [p["starts"] for p in parts], gap * length)
    output, title, author = _now["output"], _now["title"], _now["author"]
    head = m4b.before_the_sound(codec, bytes(config), rate, frame, [n for part in parts for n in part["sizes"]],
                                title, author, [(c.title, c.start) for c in chapters], _now["book"].cover)
    output.write_bytes(head)
    made = reader.with_sound(_now["whole"], spoken, reader.load(reader.beside(_now["path"])))
    beside = reader.save(reader.beside(output), made, title, author, "en", output.name).name
    return {"output": output.name, "read": beside, "seconds": chapters[-1].end, "chapters": len(chapters)}


def call(name: str, arguments: str) -> str:
    """One of the functions above, by name. A reason worth showing comes back as ``error``."""
    try:
        return json.dumps({"ok": globals()[name](*json.loads(arguments))}, ensure_ascii=False)
    except (ebook.EbookError, TranslateError, NarrateError, ValueError, OSError) as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
