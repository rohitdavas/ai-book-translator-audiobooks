"""Model file discovery, download and caching.

Kokoro ships as a pair of files: an ONNX graph and a voice-embedding blob.
They are downloaded once into the user cache and reused, so a render never
needs network access after the first run.
"""

from __future__ import annotations

import http.client
import shutil
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import ModelVariant, cache_dir, models_dir
from .errors import DownloadError, ModelNotFoundError

_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"

_MODEL_FILES: dict[ModelVariant, tuple[str, int]] = {
    # variant -> (filename, approximate size in bytes)
    "fp32": ("kokoro-v1.0.onnx", 325_532_387),
    "fp16": ("kokoro-v1.0.fp16.onnx", 169_353_224),
    "int8": ("kokoro-v1.0.int8.onnx", 88_598_176),
}
_VOICES_FILE = ("voices-v1.0.bin", 28_214_398)

ProgressFn = Callable[[str, int, int], None]
"""Called as ``(filename, bytes_done, bytes_total)`` during a download."""


@dataclass(frozen=True)
class ModelPaths:
    """Locations of the two files the engine needs."""

    model: Path
    voices: Path

    def exists(self) -> bool:
        return self.model.is_file() and self.voices.is_file()


def model_paths(variant: ModelVariant = "fp32", directory: Path | None = None) -> ModelPaths:
    """Where the files for ``variant`` live, whether or not they are present."""
    if variant not in _MODEL_FILES:
        raise ValueError(f"unknown model variant {variant!r}; choose from {sorted(_MODEL_FILES)}")
    root = Path(directory) if directory else models_dir("voice")
    return ModelPaths(root / _MODEL_FILES[variant][0], root / _VOICES_FILE[0])


def _download(url: str, target: Path, expected: int, progress: ProgressFn | None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "narrate/0.1"})
            with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                while chunk := response.read(1 << 20):
                    handle.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(target.name, done, total or expected)
            if total and done != total:
                raise OSError(f"cut off after {done:,} of {total:,} bytes")
            break
        except (OSError, http.client.HTTPException) as exc:
            temporary.unlink(missing_ok=True)
            if attempt == 3:
                raise DownloadError(f"could not download {url}: {exc}") from exc
            time.sleep(3 * (attempt + 1))

    size = temporary.stat().st_size
    # The published sizes are stable; a wildly different size means a proxy
    # served an error page rather than the model.
    if expected and abs(size - expected) > max(expected * 0.05, 1 << 20):
        temporary.unlink(missing_ok=True)
        raise DownloadError(
            f"{target.name}: downloaded {size} bytes, expected about {expected}. "
            "The download was probably intercepted; try again or fetch it manually."
        )
    temporary.replace(target)


def ensure_models(
    variant: ModelVariant = "fp32",
    directory: Path | None = None,
    *,
    download: bool = True,
    progress: ProgressFn | None = None,
) -> ModelPaths:
    """Return model paths, downloading anything missing.

    Args:
        variant: Which quantisation to use.
        directory: Override the cache location.
        download: When False, raise instead of fetching.
        progress: Optional download progress callback.

    Raises:
        ModelNotFoundError: Files are missing and ``download`` is False.
        DownloadError: A download failed or looked corrupt.
    """
    paths = model_paths(variant, directory)
    wanted = [
        (paths.model, _RELEASE + "/" + _MODEL_FILES[variant][0], _MODEL_FILES[variant][1]),
        (paths.voices, _RELEASE + "/" + _VOICES_FILE[0], _VOICES_FILE[1]),
    ]
    missing = [(p, u, s) for p, u, s in wanted if not p.is_file()]
    if missing and not download:
        names = ", ".join(p.name for p, _, _ in missing)
        raise ModelNotFoundError(
            f"missing model files: {names}. Run `narrate --download-models` "
            f"or place them in {paths.model.parent}."
        )
    for path, url, size in missing:
        _download(url, path, size, progress)
    return paths


def cache_size() -> int:
    """Total bytes currently held in the model cache."""
    root = cache_dir()
    if not root.exists():
        return 0
    return sum(f.stat().st_size for f in root.rglob("*") if f.is_file())


def clear_cache() -> None:
    """Delete every cached model and intermediate file."""
    shutil.rmtree(cache_dir(), ignore_errors=True)
