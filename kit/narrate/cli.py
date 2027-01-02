"""Command-line interface.

Run ``narrate --help`` for the full list. The common cases are::

    narrate book.md                      # -> book.mp3
    narrate book.md -o out.m4b --voice bf_emma --speed 1.1
    narrate book.md --preview            # print what will be spoken
    narrate --list-voices
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .config import Loudness, Pauses, Settings
from .errors import NarrateError
from .models import cache_dir, cache_size, clear_cache, ensure_models
from .pipeline import Narrator, Progress

_FORMATS = ("mp3", "m4b", "wav", "flac")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="narrate",
        description="Turn Markdown into a narrated audiobook using a local TTS model.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  narrate notes.md\n"
            "  narrate book.md -o book.m4b --voice bf_emma --speed 1.1\n"
            "  narrate book.md --preview | less\n"
            "  narrate --list-voices\n"
        ),
    )
    parser.add_argument("source", nargs="?", type=Path, help="Markdown file to narrate")
    parser.add_argument("-o", "--output", type=Path, help="output file (default: <source>.mp3)")

    voice = parser.add_argument_group("voice")
    voice.add_argument(
        "--voice", default="af_bella", help='voice id or blend, e.g. "af_heart:0.7,af_nicole:0.3"'
    )
    voice.add_argument("--speed", type=float, default=1.0, help="speech rate (0.5-2.0)")
    voice.add_argument("--language", help="espeak language code (default: from voice)")

    text = parser.add_argument_group("text handling")
    text.add_argument(
        "--chapter-levels", default="1,2", help="heading levels that start a chapter (default: 1,2)"
    )
    text.add_argument(
        "--no-speak-headings",
        action="store_true",
        help="use headings for chapter names but do not read them aloud",
    )
    text.add_argument(
        "--lexicon",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="extra pronunciation JSON (repeatable)",
    )
    text.add_argument("--no-default-lexicon", action="store_true")
    text.add_argument("--read-code", action="store_true", help="narrate fenced code blocks")
    text.add_argument(
        "--max-tokens", type=int, default=400, help="phoneme tokens per synthesis call (limit 510)"
    )

    audio = parser.add_argument_group("audio")
    audio.add_argument("--format", choices=_FORMATS, help="output format (default: from -o)")
    audio.add_argument("--bitrate", default="64k")
    audio.add_argument("--sample-rate", type=int, default=44_100)
    audio.add_argument(
        "--pause-scale",
        type=float,
        default=1.0,
        help="multiply every structural pause (0.5 = snappier)",
    )
    audio.add_argument("--no-normalise", action="store_true", help="skip loudness normalisation")
    audio.add_argument("--lufs", type=float, default=-19.0, help="target integrated loudness")
    audio.add_argument("--no-chapters", action="store_true", help="do not embed chapter markers")

    meta = parser.add_argument_group("metadata")
    meta.add_argument("--title")
    meta.add_argument("--author")
    meta.add_argument("--album")
    meta.add_argument("--comment")

    run = parser.add_argument_group("execution")
    run.add_argument(
        "-j", "--workers", type=int, default=0, help="parallel synthesis processes (0 = auto)"
    )
    run.add_argument(
        "--variant",
        choices=("fp32", "fp16", "int8"),
        default="fp32",
        help="model precision: fp32 sounds best, int8 is fastest",
    )
    run.add_argument("--work-dir", type=Path, help="keep per-chapter WAVs here so a run can resume")
    run.add_argument("--no-resume", action="store_true")
    run.add_argument("-q", "--quiet", action="store_true")
    run.add_argument("-v", "--verbose", action="store_true")

    actions = parser.add_argument_group("other actions")
    actions.add_argument("--preview", action="store_true", help="print the speakable text and exit")
    actions.add_argument("--list-voices", action="store_true")
    actions.add_argument("--download-models", action="store_true")
    actions.add_argument(
        "--say", metavar="TEXT", help="synthesise one line of text (for trying voices)"
    )
    actions.add_argument("--phonemes", metavar="TEXT", help="print the IPA for some text and exit")
    actions.add_argument("--cache-info", action="store_true")
    actions.add_argument("--clear-cache", action="store_true")
    actions.add_argument("--version", action="version", version=f"narrate {__version__}")
    return parser


def settings_from_args(args: argparse.Namespace, output: Path | None) -> Settings:
    fmt = args.format
    if fmt is None and output is not None:
        fmt = output.suffix.lstrip(".").lower()
    if fmt not in _FORMATS:
        fmt = "mp3"

    levels = tuple(int(x) for x in str(args.chapter_levels).split(",") if x.strip())

    return Settings(
        voice=args.voice,
        speed=args.speed,
        language=args.language,
        variant=args.variant,
        chapter_levels=levels,
        speak_headings=not args.no_speak_headings,
        max_tokens=args.max_tokens,
        lexicon_paths=tuple(args.lexicon),
        use_default_lexicon=not args.no_default_lexicon,
        skip_code_blocks=not args.read_code,
        pauses=Pauses().scaled(args.pause_scale),
        loudness=Loudness(integrated_lufs=args.lufs, enabled=not args.no_normalise),
        output_format=fmt,
        bitrate=args.bitrate,
        sample_rate_out=args.sample_rate,
        write_chapters=not args.no_chapters,
        workers=args.workers,
        resume=not args.no_resume,
        work_dir=args.work_dir,
        title=args.title,
        author=args.author,
        album=args.album,
        comment=args.comment,
    )


def _progress_printer(total_hint: str) -> object:
    def report(p: Progress) -> None:
        tag = "cached" if p.cached else f"{p.elapsed / 60:4.1f} min"
        print(
            f"  [{p.index + 1:>3}/{p.total}] {p.title[:44]:<44} {p.seconds / 60:5.1f} min  {tag}",
            flush=True,
        )

    return report


def _download_progress(name: str, done: int, total: int) -> None:
    width = 28
    filled = int(width * done / total) if total else 0
    pct = 100 * done / total if total else 0
    print(f"\r  {name:<24} [{'#' * filled:<{width}}] {pct:5.1f}%", end="", flush=True)
    if done >= total:
        print()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else (logging.ERROR if args.quiet else logging.WARNING),
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        return _dispatch(args, parser)
    except NarrateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.clear_cache:
        clear_cache()
        print(f"cleared {cache_dir()}")
        return 0

    if args.cache_info:
        print(f"cache: {cache_dir()}")
        print(f"size:  {cache_size() / 1e6:.1f} MB")
        return 0

    if args.download_models:
        print(f"downloading {args.variant} model into {cache_dir() / 'models'}")
        ensure_models(args.variant, progress=_download_progress)
        print("done")
        return 0

    settings = settings_from_args(args, args.output)

    if args.list_voices:
        narrator = Narrator(settings)
        voices = narrator.voices()
        print(f"{len(voices)} voices ({settings.variant} model):\n")
        for voice in voices:
            print(f"  {voice}")
        print(
            "\nPrefixes: a=US English, b=UK English, e=Spanish, f=French, "
            "h=Hindi, i=Italian, j=Japanese, p=Portuguese, z=Mandarin."
        )
        return 0

    if args.phonemes:
        from .engine import get_engine

        engine = get_engine(settings)
        print(engine.phonemes(args.phonemes, language=settings.resolved_language()))
        return 0

    if args.say:
        output = args.output or Path("say.wav")
        narrator = Narrator(settings)
        audio = narrator.engine.synthesise(
            args.say,
            voice=settings.voice,
            speed=settings.speed,
            language=settings.resolved_language(),
        )
        from .audio import write_wav

        write_wav(output, audio, narrator.engine.sample_rate)
        print(f"wrote {output} ({len(audio) / narrator.engine.sample_rate:.1f}s)")
        return 0

    if args.source is None:
        parser.print_help()
        return 2
    if not args.source.is_file():
        print(f"error: no such file: {args.source}", file=sys.stderr)
        return 1

    if args.preview:
        narrator = Narrator(settings, engine=_NullEngine())
        source = args.source.read_text(encoding="utf-8")
        for title, chunks in narrator.preview(source):
            print(f"\n=== {title} ({len(chunks)} chunks)")
            for chunk in chunks:
                print(f"  {chunk}")
        return 0

    output = args.output or args.source.with_suffix(f".{settings.output_format}")
    narrator = Narrator(settings)

    if not args.quiet:
        print(f"narrate {__version__}: {args.source} -> {output}")
        print(
            f"  voice {settings.voice} | speed {settings.speed} | "
            f"{settings.resolved_workers()} worker(s) | {settings.variant}"
        )

    result = narrator.render_file(
        args.source,
        output,
        progress=None if args.quiet else _progress_printer(""),  # type: ignore[arg-type]
    )

    if not args.quiet:
        print("\n" + result.summary())
        if result.chapters:
            print("\nchapters:")
            for mark in result.chapters:
                print(f"  {int(mark.start) // 60:>4}:{int(mark.start) % 60:02d}  {mark.title}")
    return 0


class _NullEngine:
    """Stand-in engine for ``--preview``, so no model is loaded."""

    sample_rate = 24_000

    def synthesise(self, text: str, **_: object):  # pragma: no cover
        raise NotImplementedError("preview mode does not synthesise")

    def count_tokens(self, text: str, **_: object) -> int:
        from .chunking import CHARS_PER_TOKEN

        return int(len(text) / CHARS_PER_TOKEN) + 1

    def voices(self) -> list[str]:  # pragma: no cover
        return []


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
