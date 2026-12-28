"""How long things take: speeds measured on this computer, kept, and put into words."""

from __future__ import annotations

import json
import time

from .start import ROOT

FILE = ROOT / ".cache" / "rates.json"  # {kind: [work a second, seconds it was measured over]}


def words(seconds: float) -> str:
    if seconds < 45:
        return "under a minute"
    minutes = max(1, round(seconds / 60))
    return f"about {minutes} min" if minutes < 60 else f"about {minutes // 60} h {minutes % 60} min"


def left(seconds: float) -> str:
    return "about a minute left" if seconds <= 90 else f"{words(seconds)} left"


def _kept() -> dict[str, list[float]]:
    try:
        found = json.loads(FILE.read_text(encoding="utf-8"))
        return {kind: each for kind, each in found.items()
                if isinstance(each, list) and len(each) == 2 and each[0] > 0}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def rates() -> dict[str, float]:
    return {kind: rate for kind, (rate, _) in _kept().items()}


def record(kind: str, work: float, seconds: float) -> None:
    """``work`` done in ``seconds``. A short run does not replace what a long one showed."""
    kept = _kept()
    if work <= 0 or seconds < 2 or (kind in kept and seconds < min(kept[kind][1], 60)):
        return
    kept[kind] = [work / seconds, seconds]
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        part = FILE.with_suffix(".part")
        part.write_text(json.dumps(kept), encoding="utf-8")
        part.replace(FILE)
    except OSError:
        pass  # Only an estimate is lost.


def estimate(kind: str, work: float) -> float | None:
    """Seconds, or nothing while this computer has not been measured."""
    rate = rates().get(kind)
    return work / rate if rate else None


class Download:
    """A line for each step of a download: how far, and once there is a speed, how long."""

    def __init__(self) -> None:
        self.since = self.had = None

    def line(self, done: float, total: float) -> str:
        if self.since is None:
            self.since, self.had = time.monotonic(), done  # What was here already took no time now.
        text = f"{100 * done / total:.1f}%" if total else f"{done / 1e6:.0f} MB"
        took = time.monotonic() - self.since
        if total and took >= 3 and self.had < done < total:
            text += f"  {left(took / (done - self.had) * (total - done))}"
        return text


def downloads():
    """What ``ensure_models`` calls as the voice comes: a line for each file."""
    coming: dict[str, Download] = {}

    def show(name: str, done: int, total: int) -> None:
        line = coming.setdefault(name, Download()).line(done, total)
        print(f"\rdownloading {name}  {line:<40}", end="\n" if total and done >= total else "", flush=True)

    return show
