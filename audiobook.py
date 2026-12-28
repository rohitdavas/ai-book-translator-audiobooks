#!/usr/bin/env python3
"""Turn an English ebook into an audiobook. Any common format in, on this machine.

    python3 audiobook.py                      # opens a page to choose the book and voice
    python3 audiobook.py book.epub            # -> book.m4b, with chapters
    python3 audiobook.py book.epub --sample   # about a minute, to judge the voice
    python3 audiobook.py book.epub --list     # chapters, words, running time

A book in another language goes through translate.py first.
Interrupted? Run the same command again: it carries on from where it stopped.
"""

from __future__ import annotations

from kit.start import check_writable, keep_awake, one_at_a_time, stop_cleanly, use_project_python

if __name__ == "__main__":
    use_project_python()

import argparse
import logging
import re
import shutil
import sys
import time
from pathlib import Path

from kit import eta, ebook, reader
from kit.languages import is_english
from kit.narrate import NarrateError, Narrator, Settings
from kit.narrate.audio import probe_duration
from kit.narrate.document import Document
from kit.narrate.config import cache_dir
from kit.narrate.models import ensure_models
from kit.narrate.pipeline import times_of
from kit.narration import (DEFAULT_VOICE, WORDS_PER_MINUTE, add_cover, chapters_of, clock, english_for,
                           first_words, work_folder)
from kit.steps import letters, sound_name

FORMATS = ("m4b", "mp3", "flac", "wav")


def parse_chapters(spec: str, total: int) -> set[int]:
    chosen: set[int] = set()
    for part in spec.split(","):
        found = re.fullmatch(r"\s*(\d+)?\s*(-)?\s*(\d+)?\s*", part)
        if not found or not (found[1] or found[3]):
            raise ValueError(f"cannot read --chapters {spec!r}; use forms like 3, 2-5, 7-")
        first = int(found[1] or 1)
        last = int(found[3]) if found[3] else (total if found[2] else first)
        chosen.update(range(first, last + 1))
    return {n for n in chosen if 1 <= n <= total}


def main() -> int:
    if len(sys.argv) == 1:
        from kit.web import serve
        return serve("audiobook")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("book", type=Path, help=" ".join(ebook.SUPPORTED))
    parser.add_argument("-o", "--output", type=Path,
                        help="default: <book>.m4b; the extension picks the format")
    parser.add_argument("--voice", default=DEFAULT_VOICE,
                        help=f"voice id or blend (default {DEFAULT_VOICE})")
    parser.add_argument("--speed", type=float, default=1.0, help="0.5-2.0")
    parser.add_argument("--chapters", help="numbers from --list: 3, 2-5, 7-, 1,4")
    parser.add_argument("--keep-all", action="store_true",
                        help="also read the contents page, copyright, index, notes")
    parser.add_argument("--toc-depth", type=int, default=2,
                        help="EPUB contents levels that count as chapters (default 2)")
    parser.add_argument("--lexicon", type=Path, help='pronunciations: {"Hermione": "her-my-oh-nee"}')
    parser.add_argument("--workers", type=int, default=0,
                        help="parallel chapters, about 1 GB of memory each (default: by memory)")
    parser.add_argument("--bitrate", default="64k")
    parser.add_argument("--title")
    parser.add_argument("--author")
    parser.add_argument("--list", action="store_true", help="show the chapters and stop")
    parser.add_argument("--preview", action="store_true", help="print the words as they will be spoken")
    parser.add_argument("--sample", action="store_true", help="narrate about a minute")
    parser.add_argument("--markdown", type=Path, metavar="FILE", help="write the Markdown and stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)

    if not args.book.is_file():
        parser.error(f"no such file: {args.book}")
    if not 0.5 <= args.speed <= 2.0:
        parser.error("--speed must be between 0.5 and 2.0")

    book = ebook.load(args.book, args.toc_depth)
    if is_english(book.markdown) is False and not args.markdown:
        raise ebook.EbookError("this book is not in English; translate it first with translate.py")
    title = args.title or book.title or args.book.stem
    author = args.author or book.author

    if args.markdown:
        front = "".join(f"{k}: {v}\n" for k, v in (("title", title), ("author", author)) if v)
        body = book.markdown if book.markdown.startswith("---\n") else f"---\n{front}---\n\n{book.markdown}\n"
        args.markdown.write_text(body, encoding="utf-8")
        print(f"wrote {args.markdown}")
        return 0

    document, skipped = chapters_of(book, title, args.keep_all)
    whole = Document(document.everything)
    if skipped:
        print(f"skipping (--keep-all to include): {', '.join(skipped)}")
    if not document.chapters:
        raise ebook.EbookError("no readable text found")

    if args.list:
        for number, chapter in enumerate(document, 1):
            print(f"{number:>4}  {chapter.title[:60]:<60} {chapter.word_count:>7,} words")
        minutes = document.word_count / WORDS_PER_MINUTE / args.speed
        print(f"\n{document.word_count:,} words, very roughly {clock(minutes * 60)} of audio")
        if seconds := eta.estimate("audiobook", letters(document) / args.speed):
            print(f"Making it takes {eta.words(seconds)} on this computer.")
        return 0
    if args.chapters:
        chosen = parse_chapters(args.chapters, len(document))
        document.chapters = [c for n, c in enumerate(document, 1) if n in chosen]
        if not document.chapters:
            raise ValueError(f"--chapters {args.chapters} matches nothing; see --list")
    everything = letters(document)
    # A translation's sample is read whole: the reader shows the same text with the voice.
    if args.sample and not args.book.stem.endswith("-sample"):
        document = first_words(document, 150)
        whole = Document(document.chapters)  # The reader shows what the sample holds.

    output = args.output or args.book.with_name(
        sound_name(args.book, args.sample) + (".mp3" if args.sample else ".m4b"))
    fmt = output.suffix.lstrip(".").lower()
    if fmt not in FORMATS:
        parser.error(f"output must end in one of: {' '.join('.' + f for f in FORMATS)}")

    settings = Settings(
        voice=args.voice, language=english_for(args.voice),
        speed=args.speed, output_format=fmt, bitrate=args.bitrate,
        workers=args.workers, title=title, author=author, album=title,
        lexicon_paths=(args.lexicon,) if args.lexicon else ())
    narrator = Narrator(settings)

    if args.preview:
        from kit.narrate.pipeline import prepare_chapter
        for chapter in document:
            print(f"\n=== {chapter.title}")
            for text, _ in prepare_chapter(chapter, settings, narrator.lexicon).items:
                print(f"  {text}")
        return 0

    if not shutil.which("ffmpeg"):
        raise EnvironmentError("ffmpeg is needed: run setup.bat (Windows), setup.sh (Linux) "
                               "or brew install ffmpeg (Mac)")
    check_writable(output)
    one_at_a_time()
    ensure_models(settings.variant, progress=eta.downloads())  # Workers load the model but never download it.
    known = set(narrator.voices())
    unknown = [v.split(":")[0].strip() for v in args.voice.split(",")
               if v.split(":")[0].strip() not in known]
    if unknown:
        raise ValueError(f"unknown voice {', '.join(unknown)}; "
                         "list them with: .venv/bin/python -m kit.narrate --list-voices")

    narrator.settings = settings.with_(work_dir=work_folder())
    work = letters(document) / args.speed
    expected = eta.estimate("audiobook", work)
    print(f"{title}: {len(document)} chapters, {document.word_count:,} words -> {output}"
          + (f", {eta.words(expected)} to make" if expected else ""))
    keep_awake()
    started, reused, sound, spoken_at = time.time(), 0.0, 0.0, time.time()

    def report(p) -> None:
        nonlocal reused, sound, spoken_at
        sound, spoken_at = sound + p.seconds, time.time()
        if p.cached:
            reused = p.share
            note = "already done"
        else:
            took, new = time.time() - started, max(p.share - reused, 1e-6)
            eta.record("audiobook", work * new, took)
            note = eta.left(took / new * (1 - p.share)) if p.share < 1 else ""
        print(f"  [{p.index + 1:>3}/{p.total}] {p.title[:50]:<50} {clock(p.seconds)}  {note}", flush=True)
        if p.index + 1 == p.total:
            # 48 seconds of sound a second, until this computer has been measured.
            joining = sound / eta.rates().get("join", 48)
            print(f"  joining the parts and evening out the volume, {eta.words(joining)}", flush=True)

    # Made aside: only a whole and checked file gets into the book's folder.
    making = cache_dir() / "making" / output.name
    making.parent.mkdir(parents=True, exist_ok=True)
    result = narrator.render_document(document, making, progress=report)
    eta.record("join", result.duration, time.time() - spoken_at)
    if book.cover and fmt in ("m4b", "mp3"):
        add_cover(making, book.cover)
    heard = probe_duration(making)
    if abs(heard - result.duration) > 2:
        raise ValueError(f"{making} is {clock(heard)} long but should be {clock(result.duration)}; "
                         "the finished parts are kept, so run the same command again")
    shutil.move(making, output)
    # Only now: until the file exists, a retry carries on from these.
    for part in result.parts:
        part.unlink(missing_ok=True)
        times_of(part).unlink(missing_ok=True)
    chapters = reader.with_sound(whole, result.spoken, reader.load(reader.beside(args.book)))
    print(f"to read along: {reader.save(reader.beside(output), chapters, title, author, 'en', output.name)}")
    for text in result.lost:
        print(f"CHECK: could not be read aloud: {text[:90]}")
    print(f"\n{output}  {clock(result.duration)}, {len(result.chapters)} chapters, "
          f"made in {clock(time.time() - started)}")
    if args.sample and (seconds := eta.estimate("audiobook", everything / args.speed)):
        print(f"The whole book would take {eta.words(seconds)} on this computer.")
    return 0


if __name__ == "__main__":
    stop_cleanly()
    try:
        sys.exit(main())
    except (ebook.EbookError, NarrateError, ValueError, OSError) as exc:
        sys.exit(f"error: {exc}")
    except KeyboardInterrupt:
        sys.exit("\nstopped; run the same command again to continue")
