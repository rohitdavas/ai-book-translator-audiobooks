"""Can sentences still be found in every voice? Each voice reads a passage sentence by sentence,
so that the true times are known, and then in one go, as books are read. Its pauses are kept in
voice_timing.json, which the tests replay against the timing code and the reader, with no model.
Run this for a new voice, voice file or voice engine (about 45 minutes for 54 voices):

    .venv/bin/python -m kit.voice_timing              # all voices
    .venv/bin/python -m kit.voice_timing af_heart     # only these, keeping the others
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .narration import english_for
from .narrate import NarrateError, Settings
from .narrate.config import SAMPLE_RATE
from .narrate.engine import get_engine
from .narrate.models import _VOICES_FILE, ensure_models
from .narrate.timing import FRAME, _pauses, sentence_starts, sentences

FILE = Path(__file__).with_name("voice_timing.json")
TEXT = ("The rain had stopped by the time she reached the old house. For a moment, nobody spoke. "
        "\"You came back,\" he said quietly. \"After all these years, why now?\" "
        "She smiled, set down her suitcase, and looked past him into the hall. "
        "Nothing had changed: the clock, the green lamp, the smell of bread. Yes. "
        "Her brother had kept every letter in a tin box under the stairs, and he had never opened "
        "a single one of them. It was late. Would he listen, if she told him the truth?")
# Voices known to be followed poorly. None of them may be suggested. A new name here is a
# decision: have someone listen before adding it.
WEAK = {"af_jessica",  # runs sentences together
        "af_nicole", "ef_dora", "hm_psi", "jm_kumo"}  # long rests inside sentences: up to 2 s out
# The same for the reader, matching an audiobook which has lost its times.
READER_WEAK = {"af_nicole", "am_adam", "hm_psi"}


def rebuilt(take: dict, rate: int = SAMPLE_RATE) -> np.ndarray:
    """A hum with the recorded pauses in it: all that the timing code listens for."""
    sound = (0.3 * np.sin(np.arange(round(take["length"] * rate)) * 0.05)).astype(np.float32)
    for a, b in take["pauses"]:
        sound[round(a * rate):round(b * rate)] = 0
    return sound


def heard(samples: np.ndarray) -> dict:
    return {"length": round(samples.size / SAMPLE_RATE, 2),
            "pauses": [[round(a, 2), round(b, 2)] for a, b in _pauses(samples, SAMPLE_RATE)]}


def measure(whole: np.ndarray, each: list[np.ndarray]) -> dict:
    """What is kept of one voice. ``true`` is when each sentence of the joined reading begins,
    ``starts`` what was found in the whole one, to notice when a change moves them."""
    true, before = [], 0.0
    for sound in each:
        level = np.abs(sound)
        loud = np.flatnonzero(level > 0.02 * level.max()) if level.size else []
        true.append(round(before + (loud[0] / SAMPLE_RATE if len(loud) else 0), 2))
        before += sound.size / SAMPLE_RATE
    joined, one = heard(np.concatenate(each)), heard(whole)
    found = sentence_starts(rebuilt(one), sentences(TEXT), SAMPLE_RATE)
    return {"joined": {**joined, "true": true}, "whole": {**one, "starts": [round(s, 2) for s in found]}}


def troubles(voice: dict) -> list[str]:
    """What is wrong with a voice's timing; nothing, if it can be followed."""
    spoken = sentences(TEXT)
    joined, whole = voice["joined"], voice["whole"]
    found = sentence_starts(rebuilt(joined), spoken, SAMPLE_RATE)
    worst = max(abs(a - b) for a, b in zip(found[1:], joined["true"][1:]))
    wrong = [f"a sentence is {worst:.1f} s out"] if worst > 0.3 else []
    found = sentence_starts(rebuilt(whole), spoken, SAMPLE_RATE)
    # Read in one go there is no true time, but each sentence must follow a pause.
    bare = sum(not any(abs(s - b) < 0.1 + FRAME for _, b in whole["pauses"]) for s in found[1:])
    wrong += [f"{bare} sentences do not follow a pause"] if bare > 2 else []
    moved = max(abs(a - b) for a, b in zip(found, whole["starts"]))
    wrong += [f"a sentence moved {moved:.1f} s since it was recorded"] if moved > 0.3 else []
    return wrong


def load() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {"voices": {}}


def save(voices: dict) -> None:
    lines = ",\n".join(f"  {json.dumps(name)}: {json.dumps(voices[name], separators=(',', ':'))}"
                       for name in sorted(voices))
    temporary = FILE.with_suffix(".part")
    temporary.write_text(f'{{"file": {json.dumps(list(_VOICES_FILE))}, "voices": {{\n{lines}\n}}}}\n',
                         encoding="utf-8")
    temporary.replace(FILE)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("voice", nargs="*", help="voices to record again; all if none")
    args = parser.parse_args()
    ensure_models("fp32")
    engine = get_engine(Settings(), download=False)
    every = engine.voices()
    if unknown := [v for v in args.voice if v not in every]:
        parser.error(f"unknown voice {', '.join(unknown)}")
    kept, bad = {k: v for k, v in load()["voices"].items() if k in every}, []
    for number, voice in enumerate(args.voice or every, 1):
        def say(text):
            return engine.synthesise(text, voice=voice, speed=1.0, language=english_for(voice))
        kept[voice] = measure(say(TEXT), [say(s) for s in sentences(TEXT)])
        wrong = troubles(kept[voice])
        bad += [voice] if wrong and voice not in WEAK else []
        print(f"  [{number:>2}/{len(args.voice or every)}] {voice:<14} {'; '.join(wrong) or 'ok'}", flush=True)
        save(kept)
    print(f"\ncannot be followed well: {', '.join(bad)}" if bad else "\nevery voice can be followed")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (NarrateError, ValueError, OSError) as exc:
        sys.exit(f"error: {exc}")
    except KeyboardInterrupt:
        sys.exit("\nstopped")
