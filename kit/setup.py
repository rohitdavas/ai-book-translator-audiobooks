#!/usr/bin/env python3
"""Second half of setup on Windows and Linux: fetch everything the kit needs.

ffmpeg, the voice model and llama.cpp for the graphics card. The translation model is
chosen by the user the first time, or here with --model. All of it goes into .cache in this folder.
"""

from __future__ import annotations

import argparse
import shutil
import sys

from . import eta, translation
from .narrate import NarrateError, cache_dir
from .narrate.models import ensure_models

FFMPEG = {
    "win32": ("https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
              "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"),
    "linux": ("https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/"
              "ffmpeg-n9.1-7-gb19b76de55-linux64-gpl-9.1.tar.xz",
              "1baa4ab43583a6c9882e7c7e61ed3bf16f8f09254c9a4265d616c30fe1fdf173"),
}


def warn(text: str) -> None:
    print(f"\n*** WARNING: {text}\n", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", choices=translation.MODELS, help="download this translation model now, and try it")
    args = parser.parse_args()

    tools = cache_dir() / "tools"
    if sys.platform in FFMPEG and not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        address, sha256 = FFMPEG[sys.platform]
        packed = translation.fetch(address, sha256, tools / address.rsplit("/", 1)[1])
        shutil.unpack_archive(packed, tools)
        packed.unlink()
    print("voice model", flush=True)
    ensure_models("fp32", progress=eta.downloads())

    memory, cuda = translation.nvidia()
    no_card = ""
    if memory:
        print(f"graphics card: {memory:.0f} GB, CUDA {cuda}")
    elif sys.platform != "darwin":
        no_card = ("no NVIDIA card was detected, so only the light translation model can be used, and it is slow. "
                   "If this machine has a card, get `nvidia-smi` working, then run setup again.")
        warn(no_card)
    server = translation.find_server()  # Downloads llama.cpp.
    if memory and "CUDA" not in translation.devices(server):
        no_card = ("the NVIDIA card is there, but the translation program cannot use it and will run "
                   "very slowly. Updating the NVIDIA driver usually fixes this.")
    if args.model:
        translation.check_choice(args.model)
        with translation.Model(args.model) as loaded:
            english, finished = loaded.ask(translation.request_for("Dzień dobry, świecie.", {}), 1, 60)
        if not (english and finished):
            raise translation.TranslateError("the translation model gave no answer")
        print(f"translation works: {english}")
    elif not translation.chosen():
        print("The translation model is not downloaded yet: the page asks which one you want.")
    if no_card:  # Said last, where it is seen.
        warn(no_card)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (translation.TranslateError, NarrateError, OSError) as exc:
        sys.exit(f"error: {exc}")
