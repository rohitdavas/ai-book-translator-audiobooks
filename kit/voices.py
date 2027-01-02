#!/usr/bin/env python3
"""Hear every Kokoro voice read the same English passage, then pick one.

    .venv/bin/python -m kit.voices                              # all voices -> voices/index.html
    .venv/bin/python -m kit.voices "af_heart:0.6,bm_george:0.4" # add a blend of your own
    .venv/bin/python -m kit.voices --website                    # the app's clips, website/audio/voices/

Samples already in voices/ are kept; delete that folder to make them again.
Use the voice you like with:  audiobook.py BOOK --voice NAME
"""

from __future__ import annotations

import argparse
import base64
import html
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import eta
from .narration import DEFAULT_VOICE, english_for
from .narrate import NarrateError, Settings
from .narrate.audio import encode, probe_duration, write_wav
from .narrate.config import SAMPLE_RATE, parse_voice_blend
from .narrate.engine import available_voices, get_engine
from .narrate.models import ensure_models
from .start import ROOT

FOLDER = Path(__file__).resolve().parent.parent / "voices"
TEXT = ("The rain had stopped by the time she reached the old house. For a moment, nobody spoke. "
        "\"You came back,\" he said quietly. \"After all these years, why now?\" "
        "She smiled, set down her suitcase, and looked past him into the hall.")

# What the website's app plays for "Listen": one long sentence for each English voice.
SENTENCE = ("When at last she opened the letter, which had waited on the kitchen table for nearly three "
            "weeks, she read it twice, folded it with great care, and sat by the window until the rain "
            "had stopped and the street lamps came on.")
CLIPS = ROOT / "website" / "audio" / "voices"

ACCENTS = {"a": "American", "b": "British", "h": "Hindi", "e": "Spanish", "f": "French",
           "i": "Italian", "p": "Portuguese", "j": "Japanese", "z": "Mandarin"}

# Kokoro's own overall grades: huggingface.co/hexgrad/Kokoro-82M, VOICES.md.
# They rate the training data, in the voice's own language.
GRADES = {voice: grade for grade, names in {
    "A": "af_heart", "A-": "af_bella", "B-": "af_nicole bf_emma ff_siwis",
    "C+": "af_aoede af_kore af_sarah am_fenrir am_michael am_puck jf_alpha",
    "C": "af_alloy af_nova bf_isabella bm_fable bm_george jf_gongitsune jf_tebukuro "
         "hf_alpha hf_beta hm_omega hm_psi if_sara im_nicola",
    "C-": "af_sky jf_nezumi jm_kumo", "D+": "bm_lewis",
    "D": "af_jessica af_river am_echo am_eric am_liam am_onyx bf_alice bf_lily bm_daniel "
         "zf_xiaobei zf_xiaoni zf_xiaoxiao zf_xiaoyi zm_yunjian zm_yunxi zm_yunxia zm_yunyang",
    "D-": "am_santa", "F+": "am_adam"}.items() for voice in names.split()}


# Suggested for audiobooks, best first.
SUGGESTED = ["af_bella", "af_heart", "bf_emma", "bf_isabella", "am_michael", "bm_george"]


def listed(voices: list[str], sample: Callable[[str], str]) -> list[dict]:
    """The voices as the page offers them. ``sample`` gives the address of a recording, or nothing."""
    found = []
    for voice in [*SUGGESTED, *sorted((v for v in voices if v not in SUGGESTED), key=order)]:
        accent, gender, _ = describe(voice)
        label = voice if "," in voice else voice.split("_")[1].capitalize()
        about = "blend" if "," in voice else " ".join(filter(None, [accent, gender.lower()]))
        found.append({"id": voice, "label": f"{label} ({about})", "suggested": voice in SUGGESTED,
                      "sample": sample(voice)})
    return found


def sample_path(voice: str) -> Path:
    return FOLDER / (voice.replace(":", "-").replace(",", "_") + ".mp3")


def render(voice: str, text: str = TEXT, output: Path | None = None, **coding) -> str:
    settings = Settings(voice=voice, language=english_for(voice))
    audio = get_engine(settings, download=False).synthesise(
        text, voice=voice, speed=1.0, language=settings.language)
    output = output or sample_path(voice)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        wav, mp3 = Path(tmp) / "voice.wav", Path(tmp) / "voice.mp3"
        write_wav(wav, audio, SAMPLE_RATE)
        encode(wav, mp3, loudness=settings.loudness, title=voice, artist="Kokoro-82M", **coding)
        mp3.replace(output)  # Whole files only, so a stopped run resumes cleanly.
    return voice


def website_clips() -> None:
    """Every English voice, small enough to keep in git. Clips already there are kept."""
    CLIPS.mkdir(parents=True, exist_ok=True)
    for voice in (v for v in GRADES if v[0] in "ab"):
        if not (clip := CLIPS / f"{voice}.mp3").exists():
            print(f"  {voice}", flush=True)
            render(voice, SENTENCE, clip, bitrate="32k", sample_rate=24_000)
    print(f"{CLIPS}: {sum(f.stat().st_size for f in CLIPS.glob('*.mp3')) / 1e3:.0f} KB")


def describe(voice: str) -> tuple[str, str, str]:
    """Accent, gender, grade."""
    if "," in voice:
        return "Blend", "", ""
    gender = {"f": "Female", "m": "Male"}.get(voice[1:2], "")
    return ACCENTS.get(voice[:1], "Other"), gender, GRADES.get(voice, "")


def order(voice: str) -> tuple:
    """Blends last and in the order added, so a voice's number never changes."""
    if "," in voice:
        return 99, "", ""
    return [*ACCENTS.values(), "Other"].index(describe(voice)[0]), voice[1:2], voice


def page(voices: list[str]) -> str:
    rows, group = [], None
    for number, voice in enumerate(voices, 1):
        accent, gender, grade = describe(voice)
        if accent != group:
            group = accent
            rows.append(f'<h2 data-group="{accent}">{accent}{"s" if accent == "Blend" else ""}</h2>')
        sound = base64.b64encode(sample_path(voice).read_bytes()).decode()
        notes = " · ".join(filter(None, [gender, f"grade {grade}" if grade else "",
                                         "current default" if voice == DEFAULT_VOICE else ""]))
        name = html.escape(voice, quote=True)
        rows.append(
            f'<div class="voice card" data-group="{accent}" data-gender="{gender}">'
            f'<span class="number">{number}</span><div class="name"><b>{name}</b><small>{notes}</small></div>'
            f'<audio controls preload="none" aria-label="{name}" src="data:audio/mpeg;base64,{sound}"></audio>'
            f'<button data-voice="{name}">Copy name</button></div>')
    accents = "".join(f"<option>{a}</option>" for a in dict.fromkeys(describe(v)[0] for v in voices))
    theme = (ROOT / "website" / "theme.css").read_text(encoding="utf-8")
    switch = (ROOT / "website" / "theme.js").read_text(encoding="utf-8")
    return PAGE.replace("@SWITCH@", switch).replace("@THEME@", theme).replace("@ACCENTS@", accents).replace("@TEXT@", html.escape(TEXT)).replace(
        "@ROWS@", "\n".join(rows))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kokoro voices</title>
<style>
@THEME@
main { max-width: 900px; margin: 0 auto; padding: 28px 26px 64px 16px; }
h1 { font-size: clamp(34px, 6vw, 48px); margin-bottom: 14px; }
h2 { font-size: 24px; margin: 34px 0 10px; }
p { max-width: 64ch; margin-bottom: 10px; }
small, .number { font-size: 15px; color: var(--muted); }
.voice small, .voice .number { color: var(--soft); }
.filters { display: flex; gap: 16px; flex-wrap: wrap; margin: 22px 0; }
.voice { display: flex; align-items: center; gap: 14px; padding: 10px 16px; }
.voice + .voice { margin-top: -2px; }
.number { width: 28px; text-align: right; font-variant-numeric: tabular-nums; }
.name { flex: 1; overflow-wrap: anywhere; }
.name small { display: block; }
audio { width: 270px; height: 36px; }
.night { float: right; margin-left: 12px; }
@media (max-width: 640px) { .voice { flex-wrap: wrap; } audio { order: 1; width: 100%; } }
</style><script>
@SWITCH@</script></head><body><main>
<button type="button" class="night" data-night></button>
<h1>Kokoro voices</h1>
<p>Every voice reads the same English passage. Tell Claude the name or number you want for a book,
or use <code>--voice NAME</code>.</p>
<p><small>“@TEXT@”</small></p>
<p><small>Grades are Kokoro’s own, A best. They rate each voice’s training data in its own language,
so trust your ear for the non-English voices.</small></p>
<div class="filters">
<label>Accent <select id="accent"><option value="">All</option>@ACCENTS@</select></label>
<label>Gender <select id="gender"><option value="">All</option><option>Female</option><option>Male</option></select></label>
</div>
@ROWS@
</main><script>
const accent = document.getElementById('accent'), gender = document.getElementById('gender');
const voices = [...document.querySelectorAll('.voice')];
function filter() {
  for (const v of voices) v.hidden = (accent.value && v.dataset.group !== accent.value) ||
                                     (gender.value && v.dataset.gender !== gender.value);
  for (const h of document.querySelectorAll('h2'))
    h.hidden = !voices.some(v => !v.hidden && v.dataset.group === h.dataset.group);
}
accent.onchange = gender.onchange = filter;
document.addEventListener('play', e => {
  for (const a of document.querySelectorAll('audio')) if (a !== e.target) a.pause();
}, true);
document.addEventListener('click', async e => {
  const name = e.target.dataset?.voice;
  if (!name) return;
  try { await navigator.clipboard.writeText(name); e.target.textContent = 'Copied'; }
  catch { prompt('Voice name', name); }
  setTimeout(() => e.target.textContent = 'Copy name', 1500);
});
</script></body></html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("blend", nargs="*", help='extra voices, e.g. "af_heart:0.6,bm_george:0.4"')
    parser.add_argument("--workers", type=int, default=Settings().resolved_workers(),
                        help="about 1 GB of memory each")
    parser.add_argument("--website", action="store_true", help="make the clips the website plays")
    args = parser.parse_args()

    ensure_models("fp32", progress=eta.downloads())
    if args.website:
        website_clips()
        return 0
    single = available_voices()
    for blend in args.blend:
        unknown = [name for name, _ in parse_voice_blend(blend) if name not in single]
        if unknown:
            parser.error(f"unknown voice {', '.join(unknown)}")
    FOLDER.mkdir(exist_ok=True)
    kept = FOLDER / "blends.txt"  # So blends stay on the page the next time it is made.
    blends = kept.read_text(encoding="utf-8").splitlines() if kept.exists() else ["af_heart:0.7,hf_alpha:0.3"]
    blends = list(dict.fromkeys(blends + [b for b in args.blend if b not in single]))
    kept.write_text("\n".join(blends) + "\n", encoding="utf-8")

    voices = sorted([*single, *blends], key=order)
    missing = [v for v in voices if not sample_path(v).exists()]
    if missing:
        with ProcessPoolExecutor(max(1, args.workers)) as pool:
            started = time.time()
            for done, voice in enumerate(pool.map(render, missing), 1):
                note = eta.left((time.time() - started) / done * (len(missing) - done)) if done < len(missing) else ""
                print(f"  [{done:>2}/{len(missing)}] {voice:<28} {note}", flush=True)

    index = FOLDER / "index.html"
    index.write_text(page(voices), encoding="utf-8")
    print()
    for number, voice in enumerate(voices, 1):
        print(f"{number:>3}  {voice:<28} {' '.join(describe(voice)):<22} "
              f"{probe_duration(sample_path(voice)):5.1f}s")
    print(f"\n{len(voices)} voices: open {index}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (NarrateError, ValueError, OSError) as exc:
        sys.exit(f"error: {exc}")
    except KeyboardInterrupt:
        sys.exit("\nstopped; run the same command again to continue")
