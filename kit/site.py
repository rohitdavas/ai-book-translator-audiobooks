"""Put the website together, ready to publish: ``website/``, this kit's own Python for the
app, and the libraries the app runs on, each fixed to one version and checked.

    .venv/bin/python -m kit.site            # -> .cache/site
    .venv/bin/python -m kit.site --serve    # and open it on this computer, to try a change
    .venv/bin/python -m kit.site --space    # -> .cache/space, for the Hugging Face Space

GitHub does the first of these for every push (.github/workflows/website.yml). Visitors get
the libraries from the site itself, so their browsers contact nobody but it and Hugging Face,
where the models are.
"""

from __future__ import annotations

import functools
import hashlib
import http.server
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

from . import browser
from .start import ROOT

NPM = "https://cdn.jsdelivr.net/npm"
PYODIDE = f"{NPM}/pyodide@314.0.8"
WHEELS = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full"
PYPI = "https://files.pythonhosted.org/packages"
LIBRARIES = {  # place under lib/: (address, sha256)
    "wllama/index.js": (f"{NPM}/@wllama/wllama@4.1.0/esm/index.min.js",
                        "2ecbe275d43cfcfb853d431dc4a988bfb39252410b4d647f51db867aa7d117c7"),
    "wllama/wllama.wasm": (f"{NPM}/@wllama/wllama@4.1.0/esm/wasm/wllama.wasm",
                           "4479bbad00e1d88b434c846313ceac3e47b4fb96107e691546e78ea3d99f62f5"),
    "kokoro/kokoro.js": (f"{NPM}/kokoro-js@1.2.1/dist/kokoro.web.js",
                         "6067712fe4c43cdb36c762f860a5ab8d96ea1d9c8882466438eb9f3d0d20be8f"),
    "kokoro/ort-wasm-simd-threaded.jsep.mjs": (
        f"{NPM}/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.mjs",
        "08fb86ec433c78bfb032c5d84a68b8e8e5a8d81268fa39e24314179a5767a5b9"),
    "kokoro/ort-wasm-simd-threaded.jsep.wasm": (
        f"{NPM}/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.wasm",
        "c46655e8a94afc45338d4cb2b840475f88e5012d524509916e505079c00bfa39"),
    "pyodide/pyodide.mjs": (f"{PYODIDE}/pyodide.mjs", "1bb8cc14f9405aaa7cd4e00c12edd0a8539de9cc026618d6ee5a9663f367dc70"),
    "pyodide/pyodide.asm.mjs": (f"{PYODIDE}/pyodide.asm.mjs", "22514b8be6980e28a02c8b1d6387ce8dfe666fc4edf8d547cff5dce29ff4d972"),
    "pyodide/pyodide.asm.wasm": (f"{PYODIDE}/pyodide.asm.wasm", "e14d49ceca9b4a0e274ea918f3a898de2d3880b6e5573a6cfe1a2267ecc70329"),
    "pyodide/python_stdlib.zip": (f"{PYODIDE}/python_stdlib.zip", "2bd3394a145bfbbe5bbc9d9d6ab9136abbb986c6fef6c142b3a2962227aa5c28"),
    "pyodide/pyodide-lock.json": (f"{PYODIDE}/pyodide-lock.json", "5dc2fc119108bc148c7457dc86e7675b5c87e1cafd420b9c34c1eaef7b36c010"),
}
PACKAGES = {  # Python packages: address: sha256
    f"{WHEELS}/lxml-6.1.3-cp314-cp314-pyemscripten_2026_0_wasm32.whl": "6a0b98f57a538cb6af4868c3499efec2bb52f7ed59fed94b7fbf195d6e40281f",
    f"{WHEELS}/numpy-2.4.6-cp314-cp314-pyemscripten_2026_0_wasm32.whl": "a292c1f5d7d8a2208cd5e94fc467604c131cabcd2fc14fed6eefde121e7fabdf",
    f"{WHEELS}/beautifulsoup4-4.14.3-py3-none-any.whl": "60e71fb66c245d535d80c63a9ab922ee2ab086624a04e0995bc601bfea0ef750",
    f"{WHEELS}/soupsieve-2.8.3-py3-none-any.whl": "675af05b7a3de6b5f8e0b89eb7644364a809af5f374b911b9f8c6225417c3299",
    f"{WHEELS}/six-1.17.0-py2.py3-none-any.whl": "228c50f73aa7addf2c2ccf2979c256802a59ab69cad8152b31b9443cc8140f42",
    f"{WHEELS}/typing_extensions-4.15.0-py3-none-any.whl": "4fec68770a05408e668a4fa53d6bf4f0f684b9dacf820c7c5d6e97d3ad225e29",
    f"{WHEELS}/charset_normalizer-3.4.7-py3-none-any.whl": "9e437ef92fa51f06eedeb1ef092c0a887bd24fe0d40b1e900191117ce1653121",
    f"{PYPI}/22/9e/d1dfa9f3fe72390050fff365c34137aab93f9d46771046fdd33ba0281ada/pypdf-7.4.2-py3-none-any.whl": "50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7",
    f"{PYPI}/90/c6/a60b9c563fac91489ec9c90b325ae2c375716dc84b84702bfad71c35d85a/markdown-3.11.5-py3-none-any.whl": "4bf779938bcae68e41a4dafe94d1162e15ceb29ef2812d2507642c82bc608151",
    f"{PYPI}/df/37/9905803c2df99e10c69df1b0ecaad16a559d51cec20e2929006975d1bedc/markdownify-1.2.4-py3-none-any.whl": "e0375484fdd2bb007e86779fe34c59673d0011b14f8299953aaf0bf092269220",
    f"{PYPI}/e1/02/cacca68175f8fbdb9d4cf81028e924e5d1d0c29c509fe6721d331ed61921/mobi-0.4.1-py3-none-any.whl": "5490ea1d8e62c4d94352b6ba8eb117b9f9e5df2a1e8b38687c11d1f390cf86e5",
    f"{PYPI}/c8/00/9ee7c8da7342b1a5524bca9d036f89e7d1d1e5a6345c9623763eeeac941f/loguru-0.8.0-py3-none-any.whl": "e0fba09d6f76ba2d2f4bd1757122942f5a670c702e988b5efaeab99dacba0069",
}
KEPT = ROOT / ".cache" / "libraries"
SITE = ROOT / ".cache" / "site"
SPACE = ROOT / ".cache" / "space"  # The same site, with the card and first page in docs/space/.


def library(address: str, sha256: str) -> bytes:
    kept = KEPT / sha256
    if not kept.exists():
        print(f"downloading {address.rsplit('/', 1)[1]}", flush=True)
        with urllib.request.urlopen(address, timeout=120) as reply:
            data = reply.read()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError(f"{address} is not the file that was expected")
        KEPT.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
    return kept.read_bytes()


def build(site: Path = SITE) -> Path:
    shutil.rmtree(site, ignore_errors=True)
    shutil.copytree(ROOT / "website", site)
    for place, source in LIBRARIES.items():
        file = site / "lib" / place
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(library(*source))
    with zipfile.ZipFile(site / "lib" / "packages.zip", "w", zipfile.ZIP_DEFLATED) as packed:
        for source in PACKAGES.items():
            wheel = KEPT / source[1]
            library(*source)
            with zipfile.ZipFile(wheel) as inside:
                for name in inside.namelist():
                    if not name.endswith("/") and "/tests/" not in name:
                        packed.writestr(name, inside.read(name))
    with zipfile.ZipFile(site / "lib" / "kit.zip", "w", zipfile.ZIP_DEFLATED) as packed:
        for file in sorted((ROOT / "kit").rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts and file.name != "tests.py":
                packed.write(file, file.relative_to(ROOT).as_posix())
    # The programs in lib/ come with their licences and where to get their source.
    shutil.copy(ROOT / "THIRD_PARTY.md", site / "lib" / "THIRD_PARTY.md")
    (site / "app" / "library.json").write_text(json.dumps(browser.library(), ensure_ascii=False), encoding="utf-8")
    print(f"{site}: {sum(f.stat().st_size for f in site.rglob('*') if f.is_file()) / 1e6:.0f} MB")
    return site


def space() -> Path:
    site = build(SPACE)
    for name in ("README.md", "index.html"):
        shutil.copy(ROOT / "docs" / "space" / name, site / name)
    return site


def main() -> int:
    site = space() if "--space" in sys.argv else build()
    if "--serve" in sys.argv:
        port = 8770
        print(f"Open http://127.0.0.1:{port}/app/   Ctrl+C ends it")
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
        try:
            http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
        except KeyboardInterrupt:
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
