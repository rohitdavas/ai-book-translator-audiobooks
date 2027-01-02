"""The orchestration layer: Markdown in, audiobook out.

The pipeline is deliberately boring. Parse, normalise, chunk, synthesise in
parts of a few minutes, join, normalise loudness, encode. A part's file is named
after its text and voice, so an interrupted run carries on from the last part
finished, and a corrected book only has its changed parts read again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import multiprocessing as mp
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from .audio import ChapterMark, Timeline, encode, is_whole, read_wav, write_wav
from .chunking import chunk_text
from .config import SAMPLE_RATE, Settings
from .document import Block, BlockKind, Chapter, Document, build_document, load_document
from .engine import KokoroEngine, SpeechEngine, get_engine
from .errors import EmptyDocumentError, NarrateError
from .lexicon import Lexicon, build_lexicon
from .speech_text import speakable
from .timing import sentence_starts, sentences

log = logging.getLogger(__name__)

ProgressFn = Callable[["Progress"], None]


@dataclass(frozen=True)
class Progress:
    """Reported as each part finishes."""

    index: int
    total: int
    title: str
    seconds: float
    elapsed: float
    cached: bool = False
    share: float = 0.0
    """How much of the book's text is done, 0 to 1."""

    @property
    def fraction(self) -> float:
        return (self.index + 1) / self.total if self.total else 1.0


@dataclass(frozen=True)
class RenderResult:
    """What a completed render produced."""

    output: Path
    duration: float
    chapters: tuple[ChapterMark, ...]
    word_count: int
    synthesis_seconds: float
    peak_dbfs: float
    parts: tuple[Path, ...] = ()
    """The part files the book was joined from; the caller may delete them."""
    lost: tuple[str, ...] = ()
    """Text the voice model could not speak."""
    spoken: tuple[tuple[Block, list[tuple[str, float]]], ...] = ()
    """Each block that was read, with its sentences as spoken and when they begin."""

    @property
    def realtime_factor(self) -> float:
        """Synthesis time divided by audio time. Below 1.0 beats real time."""
        return self.synthesis_seconds / self.duration if self.duration else 0.0

    def summary(self) -> str:
        minutes = self.duration / 60
        return (
            f"{self.output.name}: {minutes:.1f} min, {len(self.chapters)} chapters, "
            f"{self.word_count:,} words, synthesised in "
            f"{self.synthesis_seconds / 60:.1f} min "
            f"(RTF {self.realtime_factor:.2f})"
        )


@dataclass
class _PreparedChapter:
    """A chapter reduced to ready-to-speak chunks plus the pauses between."""

    title: str
    # (text, pause_after_seconds)
    items: list[tuple[str, float]] = field(default_factory=list)
    # The block each item came from. Kept apart: items decide the names of the parts.
    sources: list[Block] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.items


def _pause_after(block: Block, next_block: Block | None, settings: Settings) -> float:
    """How long to wait after ``block``, given what follows it."""
    pauses = settings.pauses
    if next_block is None:
        return 0.0
    if block.is_heading():
        return pauses.heading
    if next_block.is_heading():
        return pauses.section
    if block.kind is BlockKind.LIST_ITEM and next_block.kind is BlockKind.LIST_ITEM:
        return pauses.list_item
    if block.kind is BlockKind.TABLE_ROW and next_block.kind is BlockKind.TABLE_ROW:
        return pauses.list_item
    return pauses.paragraph


def prepare_chapter(
    chapter: Chapter,
    settings: Settings,
    lexicon: Lexicon,
    *,
    measure: Callable[[str], int] | None = None,
) -> _PreparedChapter:
    """Normalise, chunk and attach pauses for one chapter."""
    prepared = _PreparedChapter(title=chapter.title)
    blocks = [b for b in chapter.blocks if settings.speak_headings or not b.is_heading()]

    for position, block in enumerate(blocks):
        nxt = blocks[position + 1] if position + 1 < len(blocks) else None
        text = speakable(block.text, lexicon=lexicon)
        if not text:
            continue
        chunks = chunk_text(text, max_tokens=settings.max_tokens, measure=measure)
        gap = _pause_after(block, nxt, settings)
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            prepared.items.append((chunk, gap if last else settings.pauses.sentence))
            prepared.sources.append(block)
    return prepared


PART_CHARS = 3000
"""Text per part: about three minutes of sound, the most an interruption costs."""


@dataclass(frozen=True)
class _Part:
    """A stretch of one chapter, the unit of work and of resuming."""

    chapter: int
    title: str
    items: tuple[tuple[str, float], ...]
    path: Path

    @property
    def size(self) -> int:
        return sum(len(text) for text, _ in self.items)


def split_parts(prepared: Sequence[_PreparedChapter], settings: Settings, folder: Path) -> list[_Part]:
    parts = []
    voice = [settings.voice, settings.speed, settings.variant, settings.resolved_language()]
    for number, chapter in enumerate(prepared):
        groups: list[list[tuple[str, float]]] = [[]]
        for item in chapter.items:
            if groups[-1] and sum(len(t) for t, _ in groups[-1]) + len(item[0]) > PART_CHARS:
                groups.append([])
            groups[-1].append(item)
        for group in groups:
            name = hashlib.sha256(json.dumps([voice, group]).encode()).hexdigest()[:24]
            parts.append(_Part(number, chapter.title, tuple(group), folder / f"{name}.wav"))
    return parts


def _speak(text: str, engine: SpeechEngine, settings: Settings, lost: list[str]) -> np.ndarray:
    """One chunk's sound. If the engine chokes on it, halves are tried, so that
    one odd word cannot stop a book; what still fails is noted in ``lost``."""
    try:
        return engine.synthesise(
            text, voice=settings.voice, speed=settings.speed, language=settings.resolved_language()
        )
    except (MemoryError, KeyboardInterrupt):
        raise
    except Exception as exc:
        middle = text.find(" ", len(text) // 2)
        if len(text) < 12 or middle < 0:
            log.warning("cannot speak %r: %s", text, exc)
            lost.append(text)
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([_speak(half, engine, settings, lost)
                               for half in (text[:middle], text[middle + 1:])])


def _render_part(part: _Part, engine: SpeechEngine, settings: Settings) -> tuple[float, list[str]]:
    """Synthesise one part into its file. Returns its length and what was lost."""
    timeline = Timeline(sample_rate=engine.sample_rate)
    lost: list[str] = []
    starts: list[list[float]] = []
    for text, gap in part.items:
        samples = _speak(text, engine, settings, lost)
        starts.append([timeline.duration + s
                       for s in sentence_starts(samples, sentences(text), engine.sample_rate)])
        timeline.add_audio(samples)
        timeline.add_silence(gap)
    if len(lost) > 3 and len(lost) >= len(part.items):
        raise NarrateError("the voice model fails on everything; is there enough memory?")
    times_of(part.path).write_text(json.dumps(starts), encoding="utf-8")
    write_wav(part.path, timeline.to_array(), engine.sample_rate)
    return timeline.duration, lost


def times_of(part: Path) -> Path:
    """Where the start of each sentence in a part is kept."""
    return part.with_suffix(".json")


def _part_times(part: _Part, samples: np.ndarray) -> list[list[float]]:
    try:
        starts = json.loads(times_of(part.path).read_text(encoding="utf-8"))
        if [len(s) for s in starts] == [len(sentences(text)) for text, _ in part.items]:
            return starts
    except (OSError, ValueError, TypeError):
        pass
    # A part made by an earlier version, or damaged notes.
    every = [sentences(text) for text, _ in part.items]
    flat = iter(sentence_starts(samples, [s for some in every for s in some], SAMPLE_RATE))
    return [[next(flat) for _ in some] for some in every]


def lay_out(
    prepared: Sequence[_PreparedChapter],
    parts: Sequence[_Part],
    lengths: Sequence[int],
    times: Sequence[list[list[float]]],
    gap: int,
) -> tuple[list[tuple[Block, list[tuple[str, float]]]], list[ChapterMark]]:
    """Where everything is once the parts are joined, ``gap`` samples between chapters:
    each block with its sentences as spoken and when they begin, and the chapters."""
    sources = iter([block for chapter in prepared for block in chapter.sources])
    spoken: list[tuple[Block, list[tuple[str, float]]]] = []
    chapters: list[ChapterMark] = []
    written = start = 0
    for index, (part, length) in enumerate(zip(parts, lengths, strict=True)):
        if index and part.chapter != parts[index - 1].chapter:
            written += gap
            start = written
        for (text, _), starts in zip(part.items, times[index]):
            block = next(sources)
            if not spoken or spoken[-1][0] is not block:
                spoken.append((block, []))
            spoken[-1][1].extend((s, written / SAMPLE_RATE + t) for s, t in zip(sentences(text), starts))
        written += length
        if index + 1 == len(parts) or parts[index + 1].chapter != part.chapter:
            chapters.append(ChapterMark(part.title, start / SAMPLE_RATE, written / SAMPLE_RATE))
    return spoken, chapters


# --- worker-process plumbing -------------------------------------------------

_WORKER: dict[str, object] = {}


def _end_with_parent() -> None:  # pragma: no cover - subprocess
    parent = mp.parent_process()
    if parent:
        parent.join()
        os._exit(1)


def _worker_init(settings_json: str) -> None:  # pragma: no cover - subprocess
    from .config import Settings as _Settings

    # Were the main program killed outright, this would wait for work forever.
    threading.Thread(target=_end_with_parent, daemon=True).start()
    settings = _Settings.from_dict(json.loads(settings_json))
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    _WORKER["settings"] = settings
    _WORKER["engine"] = KokoroEngine.from_settings(settings, threads=1)


def _worker_render(part: _Part) -> tuple[float, list[str]]:  # pragma: no cover - subprocess
    return _render_part(part, _WORKER["engine"], _WORKER["settings"])  # type: ignore[arg-type]


class Narrator:
    """Render Markdown documents to audio.

    The engine is loaded lazily, so constructing a ``Narrator`` is cheap and
    safe in tests.

    Example:
        >>> narrator = Narrator(Settings(voice="af_heart"))           # doctest: +SKIP
        >>> narrator.render_file("book.md", "book.mp3")               # doctest: +SKIP
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        engine: SpeechEngine | None = None,
        lexicon: Lexicon | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self._engine = engine
        self.lexicon = lexicon or build_lexicon(
            self.settings.lexicon_paths,
            include_default=self.settings.use_default_lexicon,
        )

    # --- engine --------------------------------------------------------------
    @property
    def engine(self) -> SpeechEngine:
        if self._engine is None:
            self._engine = get_engine(self.settings)
        return self._engine

    def voices(self) -> list[str]:
        return self.engine.voices()

    def preview(self, source: str) -> list[tuple[str, list[str]]]:
        """Show what will be spoken, without synthesising anything.

        Returns one ``(chapter title, chunks)`` pair per chapter. Running this
        first is the cheapest way to catch a mangled table or a name the
        lexicon should cover.
        """
        document = build_document(
            source,
            chapter_levels=self.settings.chapter_levels,
            skip_code=self.settings.skip_code_blocks,
        )
        out = []
        for chapter in document:
            prepared = prepare_chapter(chapter, self.settings, self.lexicon)
            out.append((chapter.title, [text for text, _ in prepared.items]))
        return out

    # --- rendering -----------------------------------------------------------
    def render_file(
        self,
        source: str | Path,
        output: str | Path,
        *,
        progress: ProgressFn | None = None,
    ) -> RenderResult:
        """Render a Markdown file to an audio file."""
        document = load_document(
            source,
            chapter_levels=self.settings.chapter_levels,
            skip_code=self.settings.skip_code_blocks,
        )
        return self.render_document(document, output, progress=progress)

    def render_text(
        self,
        source: str,
        output: str | Path,
        *,
        progress: ProgressFn | None = None,
    ) -> RenderResult:
        """Render a Markdown string to an audio file."""
        document = build_document(
            source,
            chapter_levels=self.settings.chapter_levels,
            skip_code=self.settings.skip_code_blocks,
        )
        return self.render_document(document, output, progress=progress)

    def render_document(
        self,
        document: Document,
        output: str | Path,
        *,
        progress: ProgressFn | None = None,
    ) -> RenderResult:
        """Render a parsed :class:`~narrate.document.Document`."""
        if not document.chapters:
            raise EmptyDocumentError("nothing to narrate: the document has no text")

        settings = self.settings
        output = Path(output)
        started = time.perf_counter()

        measure = None
        if isinstance(self._engine, KokoroEngine) or settings.workers == 1:
            language = settings.resolved_language()
            engine = self.engine
            measure = lambda text: engine.count_tokens(text, language=language)  # noqa: E731

        prepared = [
            prepare_chapter(chapter, settings, self.lexicon, measure=measure)
            for chapter in document
        ]
        prepared = [p for p in prepared if not p.is_empty]
        if not prepared:
            raise EmptyDocumentError("nothing to narrate after normalisation")

        with _work_directory(settings) as work_dir:
            parts = split_parts(prepared, settings, work_dir)
            self._check_disk(parts, work_dir)
            lost = self._synthesise_all(parts, progress)
            synthesis_seconds = time.perf_counter() - started
            result = self._assemble(prepared, parts, output, document, work_dir)

        return RenderResult(
            output=result[0],
            duration=result[1],
            chapters=tuple(result[2]),
            word_count=document.word_count,
            synthesis_seconds=synthesis_seconds,
            peak_dbfs=result[3],
            parts=tuple(dict.fromkeys(part.path for part in parts)),
            lost=tuple(lost),
            spoken=tuple(result[4]),
        )

    # --- internals -----------------------------------------------------------
    def _check_disk(self, parts: Sequence[_Part], folder: Path) -> None:
        # 15 letters a second; every part is there twice while they are joined.
        def sound(some: Iterable[_Part]) -> float:
            return sum(p.size for p in some) / 15 / self.settings.speed * SAMPLE_RATE * 2

        needed = sound(p for p in parts if not is_whole(p.path)) + sound(parts) + 3e8
        free = shutil.disk_usage(folder).free
        if free < needed:
            raise NarrateError(f"not enough disk space: this book needs about {needed / 1e9:.1f} GB "
                               f"while it is made and {free / 1e9:.1f} GB is free")

    def _synthesise_all(self, parts: Sequence[_Part], progress: ProgressFn | None) -> list[str]:
        settings = self.settings
        started = time.perf_counter()
        total = max(1, sum(p.size for p in parts))
        covered, finished = 0, 0
        lost: list[str] = []

        def tell(part: _Part, seconds: float, cached: bool, failed: Sequence[str] = ()) -> None:
            nonlocal covered, finished
            covered += part.size
            finished += 1
            lost.extend(failed)
            if progress:
                progress(Progress(finished - 1, len(parts), part.title, seconds,
                                  time.perf_counter() - started, cached=cached, share=covered / total))

        pending: dict[Path, _Part] = {}
        for part in parts:
            if settings.resume and is_whole(part.path):
                tell(part, (part.path.stat().st_size - 44) / 2 / SAMPLE_RATE, True)
            elif part.path in pending:  # The same words twice in a book: read once.
                tell(part, 0.0, True)
            else:
                pending[part.path] = part

        workers = min(settings.resolved_workers(), len(pending))
        crashes = 0
        while pending and workers > 1:
            context = mp.get_context("spawn")
            pool = ProcessPoolExecutor(workers, mp_context=context, initializer=_worker_init,
                                       initargs=(settings.to_json(),))
            try:
                jobs = {pool.submit(_worker_render, part): part for part in pending.values()}
                for job in as_completed(jobs):
                    seconds, failed = job.result()
                    part = pending.pop(jobs[job].path)
                    tell(part, seconds, False, failed)
            except BrokenProcessPool:  # Usually the system ending one for want of memory.
                crashes += 1
                workers = max(1, workers // 2)
                log.warning("a narration process was ended by the system; going on with %d", workers)
            finally:
                for process in list((getattr(pool, "_processes", None) or {}).values()):
                    process.terminate()
                pool.shutdown(wait=False, cancel_futures=True)
        for part in list(pending.values()):
            seconds, failed = _render_part(part, self.engine, settings)
            tell(part, seconds, False, failed)
        return lost

    def _assemble(
        self,
        prepared: Sequence[_PreparedChapter],
        parts: Sequence[_Part],
        output: Path,
        document: Document,
        folder: Path,
    ) -> tuple[Path, float, list[ChapterMark], float, list[tuple[Block, list[tuple[str, float]]]]]:
        # Streamed part by part: ten hours held in memory is over 3 GB.
        # RF64 is WAV without the 4 GB ceiling.
        settings = self.settings
        joined = folder / f"joined-{os.getpid()}.tmp"
        lengths: list[int] = []
        times: list[list[list[float]]] = []
        loudest = 0.0
        gap = np.zeros(int(settings.pauses.chapter * SAMPLE_RATE), dtype=np.float32)
        try:
            with sf.SoundFile(
                str(joined), "w", SAMPLE_RATE, 1, subtype="PCM_16", format="RF64"
            ) as out:
                for index, part in enumerate(parts):
                    if index and part.chapter != parts[index - 1].chapter:
                        out.write(gap)
                    samples, _ = read_wav(part.path)
                    out.write(samples)
                    lengths.append(samples.size)
                    times.append(_part_times(part, samples))
                    if samples.size:
                        loudest = max(loudest, float(np.max(np.abs(samples))))
            spoken, chapters = lay_out(prepared, parts, lengths, times, gap.size)
            duration = chapters[-1].end
            peak = 20 * float(np.log10(loudest)) if loudest else float("-inf")
            encode(
                joined,
                output,
                output_format=settings.output_format,
                bitrate=settings.bitrate,
                sample_rate=settings.sample_rate_out,
                loudness=settings.loudness,
                chapters=chapters if settings.write_chapters else (),
                title=settings.title or document.title,
                artist=settings.author,
                album=settings.album,
                comment=settings.comment,
            )
        finally:
            joined.unlink(missing_ok=True)
        return output, duration, chapters, peak, spoken


class _work_directory:
    """Use the configured work directory, or a temporary one."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._temp: tempfile.TemporaryDirectory[str] | None = None

    def __enter__(self) -> Path:
        if self._settings.work_dir:
            path = Path(self._settings.work_dir)
            path.mkdir(parents=True, exist_ok=True)
            return path
        self._temp = tempfile.TemporaryDirectory(prefix="narrate-")
        return Path(self._temp.name)

    def __exit__(self, *exc: object) -> None:
        if self._temp is not None:
            self._temp.cleanup()


# --- the one-liner -----------------------------------------------------------


def speak_markdown(
    source: str | Path,
    output: str | Path,
    *,
    voice: str = "af_bella",
    speed: float = 1.0,
    settings: Settings | None = None,
    progress: ProgressFn | None = None,
) -> RenderResult:
    """Render a Markdown file to an audiobook.

    This is the simple entry point; everything else in the package exists to
    give it knobs.

    Args:
        source: Path to a ``.md`` file.
        output: Destination path. The extension picks the format.
        voice: Kokoro voice id, or a blend like ``"af_heart:0.7,af_nicole:0.3"``.
        speed: Speech rate multiplier.
        settings: A full :class:`Settings` object, overriding ``voice``/``speed``.
        progress: Called after each chapter with a :class:`Progress`.

    Returns:
        A :class:`RenderResult` describing what was produced.

    Example:
        >>> speak_markdown("notes.md", "notes.mp3")            # doctest: +SKIP
    """
    output = Path(output)
    if settings is None:
        fmt = output.suffix.lstrip(".").lower() or "mp3"
        if fmt not in {"mp3", "m4b", "wav", "flac"}:
            fmt = "mp3"
        settings = Settings(voice=voice, speed=speed, output_format=fmt)  # type: ignore[arg-type]
    return Narrator(settings).render_file(source, output, progress=progress)
