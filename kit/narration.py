"""From a loaded book to the chapters that get read, and the finishing touches."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .ebook import Book
from .narrate import NarrateError, build_document, cache_dir
from .narrate.audio import probe_duration
from .narrate.document import Document

DEFAULT_VOICE = "af_bella"
WORDS_PER_MINUTE = 165  # Rough; only for the running-time estimate.

# Chapters nobody wants read to them. --keep-all turns this off.
SKIP = re.compile(
    r"^(cover( page| image)?|(half[- ]?)?title( page)?|copyright.*|(table of )?contents|"
    r"list of (figures|tables|illustrations|maps)|index|bibliography|references|works cited|"
    r"(end|foot)?notes|also by .*|other books by .*|"
    r"the (full )?project gutenberg.*)$", re.IGNORECASE)


def english_for(voice: str) -> str:
    """British rules for British voices, American for all others.

    Left alone, a Japanese or Spanish voice would read English spelling by the
    rules of its own language.
    """
    return "en-gb" if voice.strip().startswith("b") else "en-us"


def first_words(document: Document, words: int) -> Document:
    """The opening of the longest chapter: reliably prose, not front matter."""
    chapter = max(document.chapters, key=lambda c: c.word_count)
    kept, count = [], 0
    for block in chapter.blocks:
        kept.append(block)
        count += len(block.text.split())
        if count >= words:
            break
    chapter.blocks = kept
    document.chapters = [chapter]
    return document


def work_folder() -> Path:
    """Where finished parts wait for the rest of their book. They are named after
    their text and voice, so books can share it. Forgotten ones go after 60 days."""
    folder = cache_dir() / "work"
    folder.mkdir(parents=True, exist_ok=True)
    for file in folder.iterdir():
        age = time.time() - file.stat().st_mtime
        # The rest is debris of runs that were killed.
        if file.is_file() and (age > 60 * 86400 or file.suffix in (".part", ".tmp")):
            file.unlink(missing_ok=True)
    return folder


def add_cover(output: Path, image: bytes) -> None:
    """Embed the cover. A book without one is still a book, so failure only warns."""
    def ffmpeg(*args: str) -> None:
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if done.returncode:
            raise ValueError(done.stderr.strip()[-200:])

    with_cover = output.with_name(f"{output.stem}.cover{output.suffix}")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            source, picture = Path(tmp) / "source", Path(tmp) / "cover.jpg"
            source.write_bytes(image)
            ffmpeg("-i", str(source), "-frames:v", "1", "-pix_fmt", "yuvj420p", str(picture))
            # Copied, not encoded here: limiting this step to one video frame
            # makes ffmpeg cut the audio off with it.
            ffmpeg("-i", str(output), "-i", str(picture), "-map", "0:a", "-map", "1:v",
                   "-map_metadata", "0", "-map_chapters", "0", "-c", "copy",
                   "-disposition:v:0", "attached_pic", str(with_cover))
        if abs(probe_duration(with_cover) - probe_duration(output)) > 1:
            raise ValueError("the audio changed length")
        with_cover.replace(output)
    except (ValueError, NarrateError, OSError) as exc:
        print(f"note: could not embed the cover: {exc}", file=sys.stderr)
    finally:
        with_cover.unlink(missing_ok=True)


def clock(seconds: float) -> str:
    return f"{int(seconds) // 3600}:{int(seconds) // 60 % 60:02d}:{int(seconds) % 60:02d}"


def chapters_of(book: Book, title: str, keep_all: bool = False) -> tuple[Document, list[str]]:
    """The chapters to read, and the titles of those left out."""
    document = build_document(book.markdown, fallback_title=title)
    document.title = title

    def key(text: str) -> str:
        return re.sub(r"\W+", "", text).lower()

    # A title or contents page: nothing but the book's name, its author and chapter titles.
    if len(document.chapters) > 1:
        rest = key("".join(b.text for b in document.chapters[0].blocks))
        names = [title, book.author or "", "table of contents", "contents", *(c.title for c in document.chapters[1:])]
        for name in sorted(filter(None, map(key, names)), key=len, reverse=True):
            rest = rest.replace(name, "")
        if not rest:
            del document.chapters[0]
    document.everything = list(document.chapters)
    skipped = [] if keep_all else [c.title for c in document if SKIP.match(c.title.strip())]
    if not keep_all:
        document.chapters = [c for c in document if not SKIP.match(c.title.strip())]
    return document, skipped
