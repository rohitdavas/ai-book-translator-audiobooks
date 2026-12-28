"""Settings objects and cache-directory handling.

Everything tunable lives in :class:`Settings`. It is a plain dataclass so it can
be constructed in code, built from CLI arguments, or loaded from JSON.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

SAMPLE_RATE = 24_000
"""Kokoro always synthesises at 24 kHz."""

ModelVariant = Literal["fp32", "fp16", "int8"]
OutputFormat = Literal["mp3", "m4b", "wav", "flac"]


def cache_dir() -> Path:
    """Return the folder for the model and unfinished work.

    ``.cache`` in this project, so nothing is written elsewhere on the machine.
    Override with ``NARRATE_HOME``.
    """
    override = os.environ.get("NARRATE_HOME")
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / ".cache"


def models_dir(kind: str) -> Path:
    """``models/voice`` or ``models/translate`` in this project. Models that an earlier
    version left in ``.cache`` are moved there, so nothing is downloaded twice."""
    override = os.environ.get("NARRATE_HOME")
    root = Path(override).expanduser() if override else Path(__file__).resolve().parents[2]
    folder = root / "models" / kind
    old = cache_dir() / ("models" if kind == "voice" else "translate")
    patterns = ("*.onnx", "*.bin") if kind == "voice" else ("*.gguf", "*.gguf.part")
    for file in [f for pattern in patterns for f in old.glob(pattern)]:
        if not (folder / file.name).exists():
            folder.mkdir(parents=True, exist_ok=True)
            file.rename(folder / file.name)
    return folder


def total_memory() -> int:
    """Installed memory in bytes, or 0 if it cannot be told."""
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        *((name, ctypes.c_ulonglong) for name in (
                            "total", "free", "page_total", "page_free",
                            "virtual_total", "virtual_free", "extended"))]

        status = Status(length=ctypes.sizeof(Status))
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.total if ok else 0
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        return 0


def _prepare_platform() -> None:
    """Find tools that setup put in this project; let Windows print any script."""
    for folder in sorted((cache_dir() / "tools").glob("ffmpeg*/bin")):
        if str(folder) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")


_prepare_platform()


@dataclass(frozen=True)
class Pauses:
    """Silence inserted between structural elements, in seconds.

    These are what make a render sound like a book rather than a wall of text,
    so they are worth tuning by ear for your own material.
    """

    sentence: float = 0.16
    """Between chunks split out of one paragraph."""
    paragraph: float = 0.52
    """Between paragraphs."""
    heading: float = 1.15
    """After a heading is read out."""
    section: float = 1.70
    """Before a heading that starts a new section."""
    chapter: float = 1.40
    """Between two chapters when they are joined."""
    list_item: float = 0.34
    """Between items of the same list."""

    def scaled(self, factor: float) -> Pauses:
        """Return a copy with every pause multiplied by ``factor``."""
        return Pauses(**{k: v * factor for k, v in asdict(self).items()})


@dataclass(frozen=True)
class Loudness:
    """Target levels for the ffmpeg ``loudnorm`` pass.

    The defaults sit inside the range audiobook distributors ask for
    (integrated loudness between -18 and -23 LUFS, true peak at or below
    -3 dBTP).
    """

    integrated_lufs: float = -19.0
    true_peak_db: float = -3.0
    range_lu: float = 7.0
    enabled: bool = True


@dataclass(frozen=True)
class Settings:
    """Everything that controls a render."""

    # --- voice -------------------------------------------------------------
    voice: str = "af_heart"
    """Kokoro voice id, or a blend such as ``"af_heart:0.6,af_nicole:0.4"``."""
    speed: float = 1.0
    """Playback rate multiplier applied during synthesis (0.5 - 2.0)."""
    language: str | None = None
    """espeak language code. ``None`` derives it from the voice prefix."""

    # --- model -------------------------------------------------------------
    variant: ModelVariant = "fp32"
    """``fp32`` sounds best; ``fp16`` and ``int8`` are smaller and faster."""
    model_dir: Path | None = None
    """Where model files live. ``None`` uses :func:`cache_dir`."""

    # --- text handling -----------------------------------------------------
    chapter_levels: tuple[int, ...] = (1, 2)
    """Heading levels that start a new chapter."""
    speak_headings: bool = True
    """Read heading text aloud as well as using it for chapter names."""
    max_tokens: int = 400
    """Phoneme-token budget per synthesis call (the model's hard limit is 510)."""
    lexicon_paths: tuple[Path, ...] = ()
    """Extra pronunciation files, applied after the bundled one."""
    use_default_lexicon: bool = True
    skip_code_blocks: bool = True
    """Fenced code rarely narrates well; set False to read it anyway."""

    # --- audio -------------------------------------------------------------
    pauses: Pauses = field(default_factory=Pauses)
    loudness: Loudness = field(default_factory=Loudness)
    output_format: OutputFormat = "mp3"
    bitrate: str = "64k"
    """Only used by the compressed formats. 64k mono is ample for speech."""
    sample_rate_out: int = 44_100
    """Output sample rate. 44.1 kHz is the most compatible choice."""
    write_chapters: bool = True

    # --- execution ---------------------------------------------------------
    workers: int = 0
    """Parallel synthesis processes. 0 picks a sensible default."""
    resume: bool = True
    """Reuse chapter audio already present in the work directory."""
    work_dir: Path | None = None
    """Where intermediate per-chapter WAVs go. ``None`` uses a temp directory."""

    # --- metadata ----------------------------------------------------------
    title: str | None = None
    author: str | None = None
    album: str | None = None
    comment: str | None = None

    def with_(self, **changes: Any) -> Settings:
        """Return a copy with ``changes`` applied."""
        return replace(self, **changes)

    def resolved_workers(self) -> int:
        """Worker count, resolving the ``0`` default.

        Each worker holds its own copy of the model (roughly 1 GB resident for
        fp32), so this stays deliberately conservative.
        """
        if self.workers > 0:
            return self.workers
        cpus = os.cpu_count() or 1
        # 8 GB machines get one, so they stay usable; 16 GB two; 32 GB four.
        by_memory = int(total_memory() / 7.5e9) or 1 if total_memory() else 2
        return max(1, min(by_memory, cpus // 4, 6))

    def resolved_language(self) -> str:
        """espeak language code for the configured voice."""
        if self.language:
            return self.language
        return language_for_voice(self.voice)

    # --- (de)serialisation -------------------------------------------------
    def to_json(self) -> str:
        def encode(obj: Any) -> Any:
            if isinstance(obj, Path):
                return str(obj)
            if isinstance(obj, tuple):
                return list(obj)
            raise TypeError(type(obj))

        return json.dumps(asdict(self), indent=2, default=encode)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        data = dict(data)
        if "pauses" in data and isinstance(data["pauses"], dict):
            data["pauses"] = Pauses(**data["pauses"])
        if "loudness" in data and isinstance(data["loudness"], dict):
            data["loudness"] = Loudness(**data["loudness"])
        for key in ("model_dir", "work_dir"):
            if data.get(key):
                data[key] = Path(data[key])
        for key in ("chapter_levels", "lexicon_paths"):
            if key in data and data[key] is not None:
                items = data[key]
                data[key] = tuple(Path(p) for p in items) if key.endswith("paths") else tuple(items)
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def from_json_file(cls, path: str | os.PathLike[str]) -> Settings:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# Kokoro voice ids are prefixed by language then gender, e.g. ``af_heart`` is
# American English, female.
_VOICE_LANGUAGES: dict[str, str] = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "cmn",
}


def language_for_voice(voice: str) -> str:
    """Derive an espeak language code from a voice id or blend string."""
    first = voice.split(",")[0].split(":")[0].strip()
    return _VOICE_LANGUAGES.get(first[:1], "en-us")


def parse_voice_blend(voice: str) -> list[tuple[str, float]]:
    """Parse ``"af_heart:0.6,bf_emma:0.4"`` into weighted voice pairs.

    A bare voice id yields a single pair with weight 1.0. Weights are
    normalised so they sum to 1.
    """
    parts = [p.strip() for p in voice.split(",") if p.strip()]
    if not parts:
        raise ValueError("empty voice specification")
    pairs: list[tuple[str, float]] = []
    for part in parts:
        name, _, weight = part.partition(":")
        name = name.strip()
        if not name:
            raise ValueError(f"malformed voice specification: {voice!r}")
        try:
            w = float(weight) if weight.strip() else 1.0
        except ValueError as exc:
            raise ValueError(f"bad weight in voice specification: {part!r}") from exc
        if w <= 0:
            raise ValueError(f"voice weight must be positive: {part!r}")
        pairs.append((name, w))
    total = sum(w for _, w in pairs)
    return [(n, w / total) for n, w in pairs]
