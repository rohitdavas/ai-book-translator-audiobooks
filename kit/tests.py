"""Quick checks of everything that can go wrong without loading a model:

.venv/bin/python -m kit.tests
"""

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from kit import translation as tr, ebook, epub
from kit.narrate.config import SAMPLE_RATE
import numpy as np
from kit.narration import chapters_of

failed = []


def ok(name, passed, detail=""):
    print(("ok    " if passed else "FAIL  ") + name, "" if passed else detail)
    if not passed:
        failed.append(name)


# splitting
for n, s in {
    "thai": "กขคงจฉชซฌญ" * 600,
    "no punctuation": "word " * 3000,
    "one word": "x" * 9000,
    "hindi": "यह एक वाक्य है। " * 300,
    "japanese": "吾輩は猫である。" * 400,
}.items():
    p = tr.split_long(s)
    ok(
        "split " + n,
        max(map(tr.size, p)) <= tr.PASSAGE and "".join("".join(p).split()) == "".join(s.split()),
        [tr.size(x) for x in p][:5],
    )
g = tr.passages("# Title\nText right below.\nMore.\n\n## Sub\n\nOther\n\n***\n\n")
ok("heading with text below", g[0] == ["# Title"] and g[1] == ["Text right below.\nMore."], g)
ok("empty book", tr.passages("  \n\n") == [])


# a model that misbehaves
class M(tr.Model):
    def __init__(s, script):
        s.script = list(script)
        s.failures = 0
        s.restarts = 0
        s.name = "1.8b"
        s.process = type("P", (), {"poll": lambda _: None})()

    def __enter__(s):
        s.restarts += 1
        return s

    def __exit__(s, *a):
        pass

    def _ask(s, p, seed, limit):
        r = s.script.pop(0) if s.script else "fine"
        if isinstance(r, BaseException):
            raise r
        return r


import urllib.error

tr.time.sleep = lambda *_: None
m = M([ConnectionResetError("gone"), ("Hello.", True)])
ok("server dies once", tr.translate(m, ["Cześć."], {}) == ("Hello.", "") and m.restarts == 1)
h = lambda: urllib.error.HTTPError("u", 400, "too long", {}, None)
m = M([h(), h()])
r = tr.translate(m, ["Cześć."], {})
ok("passage refused keeps original", r[0] == "Cześć." and "left as it is" in r[1], r)
m = M([h()] * 20)
try:
    for _ in range(5):
        tr.translate(m, ["Cześć."], {})
    ok("gives up when all fails", False)
except tr.TranslateError as e:
    ok("gives up when all fails", "run the same command again" in str(e))
m = M([("# Hello there", True)])
ok("reply posing as heading", tr.translate(m, ["Cześć."], {})[0] == "Hello there")
m = M([("a", True)] * 20 + [("x", False)] * 2)
r = tr.translate(m, ["A", "B"], {})
ok("merged paragraphs redone one by one", r[0] == "a\n\na", r)
# damaged progress file
with tempfile.TemporaryDirectory() as d:
    tr.HOME = Path(d)
    (Path(d) / "done").mkdir()

    class R(M):
        def __init__(s, name):
            super().__init__([])
            s.asked = 0
            R.last = s

        def _ask(s, p, seed, limit):
            s.asked += 1
            return ("T:" + p[-3:], True)

    tr.Model = R
    jobs = [([f"passage number {i:03}"], "") for i in range(10)]
    a = tr.translate_all(jobs, {}, "English", "1.8b")
    f = Path(d) / "done" / "1.8b.jsonl"
    raw = f.read_bytes()
    lines = raw.splitlines()
    f.write_bytes(b"\n".join(lines[:5]) + b"\n" + lines[5][:20] + b"\xff\xc4")  # cut mid-letter
    b = tr.translate_all(jobs, {}, "English", "1.8b")
    ok("cut-off last line: only the rest redone", R.last.asked == 6 and a == b, R.last.asked)
    f.write_bytes(f.read_bytes() + b"\0" * 500 + b"\n5\n[1]\nnull\n[1,2,3,4]\n")
    R.last.asked = 0
    c = tr.translate_all(jobs, {}, "English", "1.8b")
    ok("junk in progress file", c == a and R.last.asked == 0)

# fractions
from kit.narrate import speakable

for written, expected in {
    "5½ miles": "5 and a half miles",
    "2⅔ cups": "2 and two thirds cups",
    "⅛ of it": "an eighth of it",
    "½ a mile": "a half a mile",
    "12¾ inches": "12 and three quarters inches",
}.items():
    spoken = speakable(written)
    ok("fractions: " + written, spoken == expected, spoken)

# part files
from kit.narrate.audio import write_wav, is_whole

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "a.wav"
    write_wav(p, np.zeros(1000, dtype=np.float32))
    raw = p.read_bytes()
    t = [is_whole(p)]
    for bad in (raw[:-7], raw[:20], b"", b"\0" * len(raw)):
        p.write_bytes(bad)
        t.append(is_whole(p))
    p.unlink()
    t.append(is_whole(p))
    ok("damaged part files are noticed", t == [True] + [False] * 5, t)
    write_wav(p, np.zeros(0, dtype=np.float32))
    ok("silent part", is_whole(p))
# engine that chokes on one word
from kit.narrate.pipeline import _speak, Narrator
from kit.narrate import Settings


class E:
    sample_rate = SAMPLE_RATE

    def synthesise(s, text, **k):
        if "zork" in text:
            raise ValueError("no")
        return np.ones(len(text) * 10, dtype=np.float32) * 0.1

    def count_tokens(s, t, **k):
        return len(t)

    def voices(s):
        return ["af_heart"]


lost = []
a = _speak("one two three four zork five six seven", E(), Settings(), lost)
ok("one bad word does not stop the book", len(lost) == 1 and a.size > 150, (lost, a.size))
with tempfile.TemporaryDirectory() as d:
    n = Narrator(Settings(workers=1, work_dir=Path(d) / "w", output_format="wav"), engine=E())
    text = "\n\n".join(f"# C{i}\n\n" + "Some words here to read. " * 200 for i in range(3))
    seen = []
    r = n.render_text(text, Path(d) / "o.wav", progress=lambda p: seen.append((p.cached, round(p.share, 2))))
    ok("chapters and parts", len(r.chapters) == 3 and len(seen) == 6 and seen[-1][1] == 1, seen)
    r1 = r.duration
    ps = list(r.parts)
    ps[1].write_bytes(ps[1].read_bytes()[:-9])
    ps[2].unlink()
    seen.clear()
    n.render_text(text, Path(d) / "o.wav", progress=lambda p: seen.append(p.cached))
    ok("damaged and missing parts redone", seen.count(False) <= 2 and n is not None, seen)
    ok(
        "no debris",
        not [f for f in Path(d).rglob("*") if f.suffix in (".tmp", ".part") or ".part." in f.name],
    )
    import kit.narrate.pipeline as pl

    real = pl.shutil.disk_usage
    pl.shutil.disk_usage = lambda _: type("U", (), {"free": 1000})()
    try:
        n.render_text(text, Path(d) / "o.wav")
        ok("full disk noticed first", False)
    except Exception as e:
        ok("full disk noticed first", "disk space" in str(e), e)
    pl.shutil.disk_usage = real

# titles in front of names
from kit.narrate import speakable

for written, spoken in {
    "Lt. Smith met Sgt. Troy.": "Lieutenant Smith met Sergeant Troy.",
    "Capt. Ahab and Rev. Collins left.": "Captain Ahab and Reverend Collins left.",
    "Mme. Defarge, Mlle. Manette, Messrs. Dodson and Fogg.": "Madame Defarge, Mademoiselle Manette, Messieurs Dodson and Fogg.",
    "Lt. Col. Lee wrote to Gen. de Gaulle.": "Lieutenant Colonel Lee wrote to General de Gaulle.",
    "They crossed the col. Snow fell on the next gen. Nobody saw it.": "They crossed the col. Snow fell on the next gen. Nobody saw it.",
    "He heard the engine rev. Then it stopped.": "He heard the engine rev. Then it stopped.",
}.items():
    ok(f"title: {written[:24]!r}", speakable(written) == spoken, speakable(written))
for verse in ("Rev. 21", "Gen. 3", "Col. 3"):
    ok(f"not a title: {verse}", verse.split()[0] in speakable(verse + " was read aloud."), speakable(verse + " was read aloud."))

# the reader: both languages by sentence, and when each is heard
from kit import reader
from kit.narrate.pipeline import times_of
from kit.narrate.timing import displayed_starts, sentence_starts, sentences

mixed = '"Why now?" he asked. Mr. Smith left… “No.” She ran.\n「行く。」と言った。そう。 यह है। वह था। No end'
cut = sentences(mixed)
ok("sentences give the text back", "".join(cut) == mixed and cut[0] == '"Why now?" he asked. ' and "「行く。」と言った。" in cut, cut)
ok("sentences of nothing", sentences("") == [] and sentences("...") == ["..."])
two = reader.pair("Ala ma kota. Kot ma Alę. To jest bardzo długie zdanie o niczym szczególnym!",
                  "Ala has a cat and the cat has Ala. This is a very long sentence about nothing much!")
ok("two sentences became one", [len(sentences(a)) for a, _ in two] == [2, 1], two)
for a, b in (("A. B. C. D.", "One."), ("Jeden.", "A. B. C. D. E. F."), ("", "Hi. You."), ("Hej. Ty.", ""), ("x. " * 300, "y. " * 200)):
    got = reader.pair(a, b)
    ok(f"no words lost: {a[:9]!r}, {b[:9]!r}", "".join(p[0] for p in got) == a and "".join(p[1] for p in got) == b, got[:4])

rate = SAMPLE_RATE
hum = lambda s: np.sin(np.arange(int(s * rate)) * 0.05).astype(np.float32) * 0.3
rest = lambda s: np.zeros(int(s * rate), dtype=np.float32)
said = ["A short one. ", "This one is a good deal longer, with a rest in it, than the first. ", "The end is here."]
sound = np.concatenate([hum(0.9), rest(0.4), hum(1.9), rest(0.2), hum(1.0), rest(0.2), hum(1.0), rest(0.4), hum(1.1)])
got = sentence_starts(sound, said, rate)
ok("sentences found by their pauses", np.allclose(got, [0, 1.3, 6.0], atol=0.1), got)
for name, x in {"silence": rest(9), "no pauses": hum(9), "nothing": rest(0), "a click": rest(0.01)}.items():
    got = sentence_starts(x, said, rate)
    ok("sentence times in " + name, len(got) == 3 and got == sorted(got) and got[-1] <= x.size / rate, got)
ok("more said than shown", displayed_starts(["Pay £3. ", "Go."], [("Pay three ", 0.0), ("pounds. ", 1.0), ("Go.", 2.0)]) == [0.0, 2.0])

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    source = [["# Jeden"], ["Ala ma kota. Kot śpi.", "Drugi akapit."], ["# Contents"], ["Spis."], ["# Dwa"], ["- raz\n- dwa"]]
    result = ["# One", "Ala has a cat. The cat sleeps.\n\nSecond paragraph.", "# Contents", "List.", "# Two", "- one\n- two"]
    chapters = reader.from_translation(source, result)
    ok("reader: chapters", [(c["title"], len(c["blocks"])) for c in chapters] == [("One", 3), ("Contents", 2), ("Two", 3)], chapters)
    merged = reader.from_translation([["Raz dwa trzy cztery.", "Pięć."]], ["One two three four. Five."])
    ok("reader: merged paragraphs keep the original", "".join(s[0] for s in merged[0]["blocks"][0]["s"]).split() == "Raz dwa trzy cztery. Pięć.".split(), merged)
    file = reader.save(d / "b-en.reader.json", chapters, "T", None, "en")

    def narrated(text):
        document, skipped = chapters_of(ebook.Book(text, None, None, None), "T")
        n = Narrator(Settings(workers=1, work_dir=d / "w", output_format="wav"), engine=E())
        r = n.render_document(document, d / "o.wav")
        return r, reader.with_sound(ebook_whole(document), r.spoken, reader.load(file)), skipped

    from kit.narrate.document import Document
    ebook_whole = lambda document: Document(document.everything)
    r, sounded, skipped = narrated("\n\n".join(result))
    times = [s[2] for c in sounded for b in c["blocks"] for s in b["s"] if len(s) > 2]
    ok("reader: times rise, skipped chapter has none", skipped == ["Contents"] and times == sorted(times) and len(times) == 7
       and all(len(s) == 2 for b in sounded[1]["blocks"] for s in b["s"]), (times, sounded))
    ok("reader: originals kept", sounded[0]["blocks"][1]["s"][1][0] == "Kot śpi.", sounded[0])
    for part in r.parts:
        times_of(part).unlink()
    ok("reader: times of parts made before", len([s for b in narrated("\n\n".join(result))[1][0]["blocks"] for s in b["s"] if len(s) == 3]) == 4)
    _, sounded, _ = narrated("\n\n".join(result).replace("Second paragraph", "Another passage"))
    ok("reader: corrected text keeps its original", sounded[0]["blocks"][2]["s"][0][:2] == ["Drugi akapit.", "Another passage."], sounded[0])
    reader.save(file, sounded, "T", None, "en", "b-en.m4b")
    before = file.read_bytes()
    plain = [{**c, "blocks": [{**b, "s": [s[:2] for s in b["s"]]} for b in c["blocks"]]} for c in sounded]
    reader.save(file, plain, "T", None, "en")
    ok("reader: same translation keeps the times", file.read_bytes() == before)
    for bad in (b"", b"[]", b'{"reader":1}', b'{"reader":1,"chapters":[{"blocks":[{"s":[[]]}]}]}', b"\xff"):
        file.write_bytes(bad)
        ok(f"reader: damaged file {bad[:14]}", reader.load(file) is None)

# odd books: (chapters expected, or None for a refusal)
_folder = tempfile.TemporaryDirectory()
D = Path(_folder.name)
C = '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="%s"/></rootfiles></container>'


def mk(name, files, man, spine, toc=None, opf="OEBPS/x.opf", meta="<dc:title>T</dc:title>"):
    with zipfile.ZipFile(D / name, "w") as z:
        z.writestr("META-INF/container.xml", C % opf)
        items = "".join(
            f'<item id="{i}" href="{h}" media-type="application/xhtml+xml" {p}/>' for i, h, p in man
        )
        refs = "".join(f'<itemref idref="{s}"/>' for s in spine)
        z.writestr(
            opf,
            f'<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">{meta}</metadata><manifest>{items}</manifest><spine>{refs}</spine></package>',
        )
        for n, c in files.items():
            z.writestr(n, c)


P = lambda b: (
    f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body>{b}</body></html>'
)
words = "<p>" + "The cat and the dog went out of the house. " * 12 + "</p>"
mk(
    "no-toc.epub",
    {"OEBPS/a.xhtml": P("<h1>One</h1>" + words), "OEBPS/b.xhtml": P("<h1>Two</h1>" + words)},
    [("a", "a.xhtml", ""), ("b", "b.xhtml", "")],
    ["a", "b"],
)
mk(
    "no-toc-h2.epub",
    {"OEBPS/a.xhtml": P("<h1>Book</h1><h2>One</h2>" + words + "<h2>Two</h2>" + words)},
    [("a", "a.xhtml", "")],
    ["a"],
)
mk("no-headings.epub", {"OEBPS/a.xhtml": P(words * 3)}, [("a", "a.xhtml", "")], ["a"])
mk(
    "missing-file.epub",
    {"OEBPS/a.xhtml": P("<h1>One</h1>" + words)},
    [("a", "a.xhtml", ""), ("b", "gone.xhtml", "")],
    ["a", "b", "zz"],
)
mk(
    "spaces.epub",
    {"OEBPS/ch 1é.xhtml": P("<h1>One</h1>" + words)},
    [("a", "ch%201%C3%A9.xhtml", "")],
    ["a"],
    meta="",
)
mk(
    "broken-html.epub",
    {
        "OEBPS/a.xhtml": "<html><body><h1>One</h1><p>The & cat <b>and the dog<p>went &nbsp; out</i> of the house"
    },
    [("a", "a.xhtml", "")],
    ["a"],
)
mk("pictures-only.epub", {"OEBPS/a.xhtml": P('<img src="a.png"/>')}, [("a", "a.xhtml", "")], ["a"])
mk(
    "toc-missing-anchor.epub",
    {
        "OEBPS/a.xhtml": P("<h2>One</h2>" + words),
        "OEBPS/nav.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol><li><a href="a.xhtml#nope">One</a></li><li><a href="nowhere.xhtml">Two</a></li></ol></nav></body></html>',
    },
    [("a", "a.xhtml", ""), ("n", "nav.xhtml", 'properties="nav"')],
    ["a"],
)
with zipfile.ZipFile(D / "not-epub.epub", "w") as z:
    z.writestr("a.txt", "hi")
w = "The cat and the dog went out of the house with that old man. " * 15
T = {
    "plain.txt": w,
    "crlf.txt": ("Chapter 1\r\n\r\n" + w + "\r\n\r\nChapter 2\r\n\r\n" + w),
    "utf16.txt": ("Chapter 1\n\n" + w).encode("utf-16"),
    "bom.txt": b"\xef\xbb\xbf" + w.encode(),
    "nul.txt": w + "\0\x07\x1b[31m" + w,
    "blank.txt": " \n\n \n",
    "UPPER.TXT": w,
    "numbers.txt": "1. eggs\n\n2. milk\n\n3. bread\n\n" + w,
    "emoji.md": "# 🎉\n\n" + w + " 😀 e\u0301 \u200b\u00ad\ufeff x",
    "empty-ch.md": "# A\n\n# B\n\n# C\n\n" + w,
    "html-in.md": "# A <b>x</b>\n\n<script>alert(1)</script>\n\n" + w + " 1 < 2 & 3 > 2",
    "long.md": "# " + "Very long title " * 40 + "\n\n" + w,
    "same.md": "# A\n\n" + w + "\n\n# A\n\n" + w,
    "h3.html": "<h3>One</h3><p>" + w + "</p><h3>Two</h3><p>" + w,
    "empty.html": "",
    "br.html": "<p>" + (w[:400] + "<br><br>") * 4 + "</p>",
}
for n, c in T.items():
    (D / n).write_bytes(c if isinstance(c, bytes) else c.encode())

EXPECTED = {
    "no-toc.epub": 2,
    "no-toc-h2.epub": 3,
    "no-headings.epub": 1,
    "missing-file.epub": 1,
    "spaces.epub": 1,
    "broken-html.epub": 1,
    "pictures-only.epub": 0,
    "toc-missing-anchor.epub": 1,
    "not-epub.epub": None,
    "plain.txt": 1,
    "crlf.txt": 2,
    "utf16.txt": 1,
    "bom.txt": 1,
    "nul.txt": 1,
    "blank.txt": 0,
    "UPPER.TXT": 1,
    "numbers.txt": 1,
    "emoji.md": 1,
    "empty-ch.md": 3,
    "html-in.md": 1,
    "long.md": 1,
    "same.md": 2,
    "h3.html": 2,
    "empty.html": 0,
    "br.html": 1,
}
for name, chapters in EXPECTED.items():
    try:
        book = ebook.load(D / name)
        document, _ = chapters_of(book, "x")
        found = len(document.chapters)
        if tr.passages(book.markdown):
            epub.write(D / "out.epub", book.markdown, "x", None, "en")
            again = ebook.load(D / "out.epub").markdown
            if len("".join(again.split())) < 0.95 * len("".join(book.markdown.split())):
                found = "text lost in the EPUB"
        if re.search("[\x00-\x08\x1b]", book.markdown):
            found = "control characters"
    except ebook.EbookError:
        found = None
    ok(f"odd book: {name}", found == chapters, found)

# choosing the translation model
kept = {k: getattr(tr, k) for k in ("WEIGHTS", "nvidia", "total_memory")}
tr.WEIGHTS = D / "models"
tr.WEIGHTS.mkdir()
real_disk, shutil.disk_usage = shutil.disk_usage, lambda p: real_disk(p)._replace(free=int(1e12))


def allowed(card: float, memory: float) -> list[str]:
    tr.nvidia, tr.total_memory = lambda: (card, 13.5), lambda: int(memory * 1024 ** 3)
    return [c["name"] for c in tr.choices() if not c["why_not"]]


platform = sys.platform
try:
    sys.platform = "darwin"
    ok("an 8 GB Mac is offered only the light model", allowed(0, 8) == ["1.8b"], allowed(0, 8))
    ok("a 16 GB Mac is offered 7b too", allowed(0, 16) == ["1.8b", "7b"], allowed(0, 16))
    for sys.platform in ("win32", "linux"):
        ok(f"{sys.platform}: no card, only the light model", allowed(0, 64) == ["1.8b"])
        ok(f"{sys.platform}: a 24 GB card runs all", allowed(22.5, 32) == list(tr.MODELS))
        ok(f"{sys.platform}: an 8 GB card stops at 7b", allowed(8, 32) == ["1.8b", "7b"])
        ok(f"{sys.platform}: too little memory is refused", allowed(0, 2) == [])
finally:
    sys.platform = platform
allowed(0, 8)
ok("nothing is chosen before a model is there", tr.chosen() == "" and "Saved in" in tr.explain())
tr.model_file("30b").write_bytes(b"x")
ok("a model this computer cannot run is not chosen", tr.chosen() == "")
tr.model_file("1.8b").write_bytes(b"x")
ok("the downloaded model is chosen", tr.chosen() == "1.8b")
try:
    tr.check_choice("30b")
    refused = ""
except tr.TranslateError as exc:
    refused = str(exc)
ok("a model that will not run is refused with a reason", "needs" in refused, refused)
shutil.disk_usage = lambda p: real_disk(p)._replace(free=int(1e9))
tr.nvidia = lambda: (24, 13.5)
tr.total_memory = lambda: 64 * 1024 ** 3
ok("a full disk is noticed before downloading", "free disk" in {c["name"]: c for c in tr.choices()}["7b"]["why_not"])
shutil.disk_usage = real_disk
for name, value in kept.items():
    setattr(tr, name, value)

# the kit inside a web page: the same steps, with the models' answers handed in
import json
import subprocess
from kit import browser, reader
from kit.narrate.audio import probe_duration

browser.BOOKS = D / "page"
browser.BOOKS.mkdir()


def ask(name, *arguments):
    said = json.loads(browser.call(name, json.dumps(arguments)))
    return said.get("ok", said)


(browser.BOOKS / "a.md").write_text("# Rozdział 1\n\nTo jest pierwszy akapit. Ma dwa zdania.\n\nDrugi akapit.\n\n"
                                    "# Rozdział 2\n\nKoniec.", encoding="utf-8")
(browser.BOOKS / "b.txt").write_text("The cat and the dog of that house. " * 40, encoding="utf-8")
WORDS = {"Rozdział 1": "Chapter 1", "Rozdział 2": "Chapter 2", "Koniec.": "The end.", "Drugi akapit.": "Second paragraph.",
         "To jest pierwszy akapit. Ma dwa zdania.": "This is the first paragraph. It has two sentences.",
         "To jest pierwszy akapit. Ma dwa zdania.\n\nDrugi akapit.": "Merged into one."}
plan = ask("plan_translation", {"book": "a.md", "title": "The Book"})
asked, results = 0, []
for number in range(len(plan["passages"])):
    said = ask("passage", number)
    while "ask" in said:
        asked += 1
        said = ask("answer", WORDS[said["ask"].split("explanation:\n\n")[1]], True)
    results.append([said["text"], said["doubt"]])
ok("page: a passage that came back merged is asked again in pieces", asked == 7 and results[1] == [
    "This is the first paragraph. It has two sentences.\n\nSecond paragraph.", ""], (asked, results))
made = ask("finish_translation", results)
read = reader.load(browser.BOOKS / made["read"])
ok("page: the translated book and its reader file", made["output"] == "a-en.epub" and
   read["chapters"][0]["blocks"][1]["s"][1] == ["Ma dwa zdania.", "It has two sentences."], made)
refused = ask("plan_translation", {"book": "b.txt"})
ok("page: a reason is given, not a crash", "already in English" in refused.get("error", ""), refused)

sound = ask("plan_sound", {"book": "a-en.epub"})
ok("page: parts to read aloud", [p["title"] for p in sound["parts"]] == ["Chapter 1", "Chapter 2"] and
   max(len(text) for p in sound["parts"] for text, _ in p["items"]) <= 400 / browser.PER_LETTER, sound)


def encoded(seconds):
    """A tone as AAC frames, the way a browser's own encoder gives them."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=440:d={seconds}:r=24000", "-ac", "1",
                          "-c:a", "aac", "-f", "adts", "-"], capture_output=True, check=True).stdout
    found = []
    while raw:
        length = (raw[3] & 3) << 11 | raw[4] << 3 | raw[5] >> 5
        found.append(raw[7:length])
        raw = raw[length:]
    return found


frames = [encoded(4), encoded(2)]
quiet = [frames[0][-1]] * 33
parts = [{"sizes": [len(f) for f in frames[0] + quiet], "silence": True, "starts": [[0.0], [1.0, 2.0], [3.0]]},
         {"sizes": [len(f) for f in frames[1]], "silence": False, "starts": [[0.0], [1.0]]}]
made = ask("finish_sound", "aac", [0x13, 0x08], 1024, 24000, 33, parts)
book = browser.BOOKS / made.get("output", "nothing")
with book.open("ab") as file:
    file.write(b"".join(frames[0] + quiet + frames[1]))
about = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_format", "-of", "json", str(book)],
                                  capture_output=True, text=True, encoding="utf-8").stdout)
total = sum(len(p["sizes"]) for p in parts) * 1024 / 24000
ok("page: the audiobook has its length, title and chapters", abs(probe_duration(book) - total) < .1 and
   about["format"]["tags"].get("title") == "The Book" and
   [c["tags"]["title"] for c in about["chapters"]] == ["Chapter 1", "Chapter 2"], (made, about))
noise = subprocess.run(["ffmpeg", "-v", "error", "-i", str(book), "-f", "null", "-"], capture_output=True).stderr
ok("page: a player finds nothing wrong with it", not noise, noise)
read = reader.load(browser.BOOKS / made["read"])
second = read["chapters"][1]["blocks"][0]["s"][0]
ok("page: the original is still beside the sentence that is read", second[0] == "Rozdział 2" and
   abs(second[2] - (len(frames[0]) + 33) * 1024 / 24000) < .02, read["chapters"][1])

# a book already in English is read as it is, with no translation
made = ask("read_as_is", {"book": "b.txt", "title": "Cats"})
read = reader.load(browser.BOOKS / made.get("read", "nothing"))
ok("page: an English book opens in the reader without translating", made.get("read") == "b-en.reader.json" and read and
   read["title"] == "Cats" and read["audio"] is None and
   all(not s[0] and len(s) == 2 for c in read["chapters"] for b in c["blocks"] for s in b["s"]), made)
(browser.BOOKS / "c.txt").write_text("To jest dom, w którym nie ma nikogo, i tak się to skończyło. " * 40, encoding="utf-8")
ok("page: only an English book is read as it is", "translate it first" in ask("read_as_is", {"book": "c.txt"}).get("error", ""))
read["audio"], read["chapters"][0]["blocks"][0]["s"][0][1:] = "b.m4b", ["The cat. ", 1.5]
(browser.BOOKS / "b.reader.json").write_text(json.dumps(read), encoding="utf-8")
ask("read_as_is", {"book": "b.txt"})
ok("page: reading again keeps the times of the voice", reader.load(browser.BOOKS / "b.reader.json")["audio"] == "b.m4b")
ask("read_as_is", {"book": "a-en.epub"})
ok("page: reading a translated book keeps its original", reader.load(browser.BOOKS / "a-en.reader.json")["chapters"][1]["blocks"][0]["s"][0][0] == "Rozdział 2")

# a sample opens in the reader too, with only what the sample holds
ask("plan_translation", {"book": "a.md", "title": "The Book", "sample": True})
made = ask("finish_translation", [["# Chapter 1", ""], ["This is it. It has two.\n\nSecond.", ""]])
read = reader.load(browser.BOOKS / made.get("read", "nothing"))
ok("sample: a translation opens in the reader", made.get("read") == "a-en-sample.reader.json" and read and
   any(s[0] for c in read["chapters"] for b in c["blocks"] for s in b["s"]), made)
sound = ask("plan_sound", {"book": "b.txt", "sample": True})
part = {"sizes": [len(f) for f in frames[1]], "silence": False, "starts": [[0.0] for _ in sound["parts"][0]["items"]]}
made = ask("finish_sound", "aac", [0x13, 0x08], 1024, 24000, 33, [part])
read = reader.load(browser.BOOKS / made.get("read", "nothing"))
said = [s for c in read["chapters"] for b in c["blocks"] for s in b["s"]] if read else []
ok("sample: an audiobook opens in the reader, with its sound and no unread text", made.get("read") == "b-en-sample.reader.json"
   and read["audio"] == "b-en-sample.m4b" and said and all(len(s) == 3 for s in said), (made, read))

# a translation sample goes on to the voice
ask("plan_translation", {"book": "a.md", "title": "The Book", "sample": True})
ask("finish_translation", [["# Chapter 1", ""], ["This is it. It has two.\n\nSecond.", ""]])
sound = ask("plan_sound", {"book": "a-en-sample.md", "sample": True})
part = {"sizes": [len(f) for f in frames[1]], "silence": False, "starts": [[0.0] for _ in sound["parts"][0]["items"]]}
made = ask("finish_sound", "aac", [0x13, 0x08], 1024, 24000, 33, [part])
read = reader.load(browser.BOOKS / made.get("read", "nothing"))
ok("sample: heard after translating, under the same name, with both languages",
   made.get("output") == "a-en-sample.m4b" and made.get("read") == "a-en-sample.reader.json" and read and
   any(s[0] and len(s) == 3 for c in read["chapters"] for b in c["blocks"] for s in b["s"]), (made, read))

# the voice reads all that the translation's sample holds, so the two share one reader file
(browser.BOOKS / "long.md").write_text("# Strona\n\nTytul.\n\n# Rozdzial\n\n" + "Kot spi w domu. " * 80, encoding="utf-8")
count = len(ask("plan_translation", {"book": "long.md", "title": "Long", "sample": True})["passages"])
english = [["# Page\n\nTitle.", ""], ["# Chapter\n\n" + "The cat sleeps in the house. " * 60, ""], ["It wakes.", ""]]
english = (english + [["It purrs.", ""]] * count)[:count]
translated = ask("finish_translation", english)
sound = ask("plan_sound", {"book": "long-en-sample.md", "sample": True})
parts = [{"sizes": [len(f) for f in frames[1]], "silence": False, "starts": [[0.0] for _ in p["items"]]} for p in sound["parts"]]
made = ask("finish_sound", "aac", [0x13, 0x08], 1024, 24000, 0, parts)
read = reader.load(browser.BOOKS / made.get("read", "nothing"))
said = [s for c in read["chapters"] for b in c["blocks"] for s in b["s"]] if read else []
ok("sample: the voice reads the whole of a translation's sample", said and all(len(s) == 3 for s in said)
   and any("Title" in s[1] for s in said), (len(said), sum(len(s) == 3 for s in said), made))
ask("plan_translation", {"book": "long.md", "title": "Long", "sample": True})
ask("finish_translation", english)
ok("sample: translating it again keeps the voice", reader.load(browser.BOOKS / translated["read"])["audio"] == "long-en-sample.m4b")

# Word files where pandoc cannot run
import pypandoc
(D / "w.md").write_text("---\ntitle: The Lamp\nauthor: Ann Ray\n---\n\n# One\n\nIt *rained*.\n\n- a thing\n\n"
                        "## Sub\n\nMore.\n\n# Two\n\nEnd.", encoding="utf-8")
pypandoc.convert_file(str(D / "w.md"), "docx", outputfile=str(D / "w.docx"))
plain, whole = ebook._from_word(D / "w.docx"), ebook.load(D / "w.docx")
ok("Word without pandoc reads the same", (plain.markdown, plain.title, plain.author) ==
   (whole.markdown.replace("*", ""), whole.title, whole.author), plain)

# files as they come: Gutenberg text, typed Word files, PDFs with headers, bookmarks and footnotes
body = "He walked on for a long while and said nothing to anyone at all. " * 30
gut = ("Licence.\n\n*** START OF THE PROJECT GUTENBERG EBOOK X ***\n\n" +
       "".join(f"CHAPTER {n}.\nThe {w}\n\n{body}\n\n" for n, w in (("I", "Road"), ("II", "Sea"))) +
       "*** END OF THE PROJECT GUTENBERG EBOOK X ***\nMore licence.")
made = ebook.text_to_markdown(gut)
ok("Gutenberg: titles under chapter lines, no licence",
   re.findall(r"(?m)^# .*", made) == ["# CHAPTER I: The Road", "# CHAPTER II: The Sea"] and "icence" not in made, made[:200])
made = ebook.text_to_markdown("\n".join(f"Chapter {n}\n" + "\n".join([body] * 3) for n in (1, 2, 3)))
ok("no empty lines: chapters and paragraphs still found", made.count("# Chapter") == 3 and made.count("\n\nHe walked") >= 6)
made = ebook.text_to_markdown("".join(f"{t}\n\n{body}\n\n" for t in ("THE ROAD", "THE SEA", "THE END OF IT")))
ok("chapters named in capitals", re.findall(r"(?m)^# .*", made) == ["# THE ROAD", "# THE SEA", "# THE END OF IT"])
(D / "typed.html").write_text("".join(f"<p><b>Chapter {n}</b></p><p>{body}</p>" for n in (1, 2)), encoding="utf-8")
ok("a file with no headings but chapter lines", ebook.load(D / "typed.html").markdown.count("# Chapter") == 2)
for name, raw in (("noise.html", bytes(range(32)) * 40), ("noise.rtf", b"not rich text at all, only words")):
    (D / name).write_bytes(raw)
    try:
        ok(f"refused: {name}", False, ebook.load(D / name).markdown[:50])
    except ebook.EbookError as e:
        ok(f"refused: {name}", "damaged" in str(e) and "(" not in str(e), e)


class Page:
    def __init__(self, text): self.text = text
    def extract_text(self): return self.text


class Pdf:
    is_encrypted, metadata = False, None

    def __init__(self, path):
        self.pages = [Page(f"{n}   My Book\nThe clerk counted the letters one by one and then\n"
                           "put them all away in the drawer of the old desk\nwhere nobody would ever look for them again,\n"
                           + ("Chapter 2\nThe Sea\n" if n == 3 else "") +
                           "which was, he thought, the best thing for letters.[1]\n" + ("he said." if n % 2 else f"Or so {n}.")
                           + "\nPage " + str(n) + " of 9")
                      for n in range(1, 10)]
        self.outline = [type("M", (), {"title": t, "at": p})() for t, p in (("The Road", 0), ("The Sea", 2))]

    def get_destination_page_number(self, item): return item.at


import pypdf
real, pypdf.PdfReader = pypdf.PdfReader, Pdf
made = ebook._from_pdf(Path("x.pdf")).markdown
pypdf.PdfReader = real
ok("PDF: running header and page numbers go", "My Book" not in made and "of 9" not in made, made[:300])
ok("PDF: a sentence that ends half the pages stays", made.count("he said.") == 5, made.count("he said."))
ok("PDF: footnote numbers go", "[1]" not in made)
ok("PDF: a chapter starts where its title is printed, said once",
   re.findall(r"(?m)^# .*", made) == ["# The Road", "# The Sea"] and made.count("The Sea") == 1
   and made.index("# The Sea") > made.index("Chapter 2"), made)
titled = ebook.Book("Contents\n\nMy Book\n\n# One\n\nText.\n\n# Two\n\nMore.")
ok("a title and contents page is not a chapter", [c.title for c in chapters_of(titled, "My Book")[0]] == ["One", "Two"])

# what must not be read out
from kit.narrate.document import parse_markdown

said = " | ".join(b.text for b in parse_markdown("A fact.[^1] Another.[2] A third.\u00b9\u00b2 It is 5 km\u00b2.\n\n[^1]: The note,\n    which goes on.\n\nThe end."))
ok("footnote marks and notes are not read", said == "A fact. Another. A third. It is 5 km\u00b2. | The end.", said)
ok("emoji are not named aloud", speakable("Good \U0001f600 morning \u2728") == "Good morning")

from kit.steps import safe_name

ok("names Windows keeps for itself", [safe_name(n) for n in ("CON.txt", "lpt1.pdf", "Console.txt")] == ["_CON.txt", "_lpt1.pdf", "Console.txt"])

# old encodings
SAMPLES = {
    "fr cp1252": "Longtemps, je me suis couché de bonne heure. Parfois, à peine ma bougie éteinte, mes yeux se fermaient si vite que je n’avais pas le temps de me dire : « Je m’endors. » Et, une demi-heure après, la pensée qu’il était temps de chercher le sommeil m’éveillait.",
    "de cp1252": "Als Gregor Samsa eines Morgens aus unruhigen Träumen erwachte, fand er sich in seinem Bett zu einem ungeheueren Ungeziefer verwandelt. Er lag auf seinem panzerartig harten Rücken und sah, wenn er den Kopf ein wenig hob, seinen gewölbten, braunen Bauch.",
    "es cp1252": "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. Una olla de algo más vaca que carnero, salpicón las más noches; ¿qué más? Añadía señas.",
    "pt cp1252": "Uma noite destas, vindo da cidade para o Engenho Novo, encontrei no trem da Central um rapaz aqui do bairro, que eu conheço de vista e de chapéu. Cumprimentou-me, sentou-se ao pé de mim, falou da lua e dos ministros, e acabou recitando-me versos. Então não são ações.",
    "it cp1252": "Quel ramo del lago di Como, che volge a mezzogiorno, tra due catene non interrotte di monti, tutto a seni e a golfi, vien, quasi a un tratto, a ristringersi. Così è, perché la città già più non può.",
    "sv cp1252": "Det var en gång en liten flicka som bodde i skogen. Hon tyckte mycket om att gå på promenad när solen sken över de gröna ängarna, och hennes mormor väntade på henne där.",
    "da cp1252": "Der var engang en prins; han ville have sig en prinsesse, men det skulle være en rigtig prinsesse. Så rejste han hele verden rundt for at finde sådan en, men alle vegne var der noget i vejen; en grå løve på øen.",
    "pl cp1250": "W początkach roku 1878, kiedy świat polityczny zajmował się pokojem san-stefańskim, wyborem nowego papieża albo szansami europejskiej wojny, warszawscy kupcy tudzież inteligencja pewnej okolicy.",
    "cs cp1250": "Byl pozdní večer, první máj, večerní máj, byl lásky čas. Hrdliččin zval ku lásce hlas, kde borový zaváněl háj. O lásce šeptal tichý mech; květoucí strom lhal lásky žel, svou lásku slavík růži pěl.",
    "hu cp1250": "Volt egyszer egy szegény ember, annak volt három fia. Egyszer azt mondta nekik, hogy menjenek el világgá, és keressék meg a szerencséjüket, mert ő már öreg. Az erdőben tűz égett.",
    "ro cp1250": "A fost odată ca niciodată un împărat mare şi o împărăteasă, amîndoi tineri şi frumoşi, şi voind să aibă copii, a făcut de mai multe ori tot ce trebuia să facă pentru aceasta.",
    "tr cp1254": "Bir varmış bir yokmuş, evvel zaman içinde, kalbur saman içinde, develer tellal iken, pireler berber iken, ben annemin beşiğini tıngır mıngır sallar iken güzel bir ülkede yaşayan padişahın üç oğlu varmış.",
    "ru cp1251": "Все счастливые семьи похожи друг на друга, каждая несчастливая семья несчастлива по-своему. Все смешалось в доме Облонских.",
    "ru koi8-r": "Все счастливые семьи похожи друг на друга, каждая несчастливая семья несчастлива по-своему. Все смешалось в доме Облонских.",
    "el cp1253": "Μια φορά κι έναν καιρό ήταν ένας βασιλιάς που είχε τρεις κόρες, και η μικρότερη ήταν η πιο όμορφη από όλες, όπως έλεγαν όλοι στο χωριό.",
    "ja cp932": "吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。何でも薄暗いじめじめした所でニャーニャー泣いていた事だけは記憶している。",
    "zh gb18030": "话说天下大势，分久必合，合久必分。周末七国分争，并入于秦。及秦灭之后，楚、汉分争，又并入于汉。",
    "zh big5": "話說天下大勢，分久必合，合久必分。周末七國分爭，併入於秦。及秦滅之後，楚、漢分爭，又併入於漢。",
    "ko cp949": "옛날 옛적에 어느 마을에 가난한 나무꾼이 살고 있었습니다. 나무꾼은 매일 산에 올라가 나무를 하였습니다.",
}
for name, text in SAMPLES.items():
    ok(f"old encoding: {name}", ebook._decode((text * 6).encode(name.split()[1])) == text * 6)

import io
# each book has its folder, holding all that is made of it
from kit import shelf, web
S = D / "shelf"; S.mkdir()
for name in ("My Book.epub", "My Book-pl-sample.md", "My Book-pl-sample.reader.json", "My Book-sample.mp3",
             "My Book.reader.json", "kokoro-en.m4b", "kokoro-en.reader.json", "Meek.md", ".upload1"):
    (S / name).write_text(name)
(S / "Meek").mkdir(); (S / "Meek" / "Meek.md").write_text("newer")
shelf.tidy(S)
inside = {f.name: sorted(x.name for x in f.iterdir()) for f in S.iterdir() if f.is_dir()}
ok("shelf: loose files move into their book's folder, none replaced", len(inside["My Book"]) == 5 and
   inside["kokoro"] == ["kokoro-en.m4b", "kokoro-en.reader.json"] and (S / "Meek.md").exists() and
   (S / "Meek" / "Meek.md").read_text() == "newer" and (S / ".upload1").exists(), inside)
ok("shelf: a file is found by its name", shelf.find(S, "My Book-sample.mp3") == S / "My Book" / "My Book-sample.mp3"
   and shelf.find(S, "../x") is None and shelf.find(S, "none.md") is None)
ok("shelf: a language of two pieces", shelf.folder_of("a-zh-Hant-sample.md") == "a" and shelf.folder_of("War-and.epub") == "War-and",
   (shelf.folder_of("a-zh-Hant-sample.md"), shelf.folder_of("War-and.epub")))

was = web.BOOKS
web.BOOKS = D / "web-books"
send = lambda name, text: web.save_upload(name, io.BytesIO(text), len(text))
first, again, other = send("Tale.txt", b"one"), send("Tale.txt", b"one"), send("Tale.txt", b"two")
ok("upload: into a folder; the same book again is the same one", (first, again, other) == ("Tale.txt", "Tale.txt", "Tale-2.txt")
   and (web.BOOKS / "Tale" / "Tale.txt").exists() and web.books() == ["Tale-2.txt", "Tale.txt"], (first, again, other, web.books()))
asked = {"kind": "audiobook", "book": "Tale.txt", "sample": True, "voice": "af_heart"}
made = web.BOOKS / "Tale" / "Tale-sample.mp3"
made.write_bytes(b"sound")
web.note(web.in_books("Tale.txt"), made, asked)
ok("reuse: an audio sample the reader has lost is made again",
   not web.made_before(web.in_books("Tale.txt"), made, dict(asked)))
reader.save(reader.beside(made), [], "Tale", None, "en", made.name)
ok("reuse: the same request with its file there is not made again", web.made_before(web.in_books("Tale.txt"), made, dict(asked)))
ok("reuse: another voice is made", not web.made_before(web.in_books("Tale.txt"), made, {**asked, "voice": "bf_emma"}))
(web.BOOKS / "Tale" / web.MADE).unlink()
ok("reuse: with no record, a whole book counts and a sample is made again",
   web.made_before(web.in_books("Tale.txt"), made, {**asked, "sample": False}) and not web.made_before(web.in_books("Tale.txt"), made, asked))
web.note(web.in_books("Tale.txt"), made, asked)
made.unlink()
ok("reuse: a deleted file is made again", not web.made_before(web.in_books("Tale.txt"), made, asked))

def listed(*names):
    for name, content in names:
        (web.BOOKS / "Tale" / name).write_bytes(content)
    return {f["name"]: f for f in web.kept_files() if f["folder"] == "Tale"}


shown = listed(("Tale-pl.part.epub", b"half"), ("Tale-pl-sample.part.mp3", b"half"), ("Tale-empty.mp3", b""))
ok("shelf: nothing half made is shown", not any(".part" in n or "empty" in n for n in shown), list(shown))
reader.save(web.BOOKS / "Tale" / "Tale-en-sample.reader.json", [], "Tale", None, "en")
shown = listed(("Tale-en-sample.md", b"text"), ("Tale-en-sample.mp3", b"sound"), ("Tale-en.m4b", b"sound"))
ok("shelf: a sample's audio that its text no longer names is not shown, a whole audiobook is",
   "Tale-en-sample.mp3" not in shown and "Tale-en.m4b" in shown and shown["Tale-en-sample.reader.json"].get("sound") == "", list(shown))
reader.save(web.BOOKS / "Tale" / "Tale-en-sample.reader.json", [], "Tale", None, "en", "Tale-en-sample.mp3")
shown = listed()
ok("shelf: text and sound of a sample are known to go together",
   "Tale-en-sample.mp3" in shown and shown["Tale-en-sample.reader.json"].get("sound") == "Tale-en-sample.mp3", shown)
def fails(name):
    try:
        web.details(name)
    except ebook.EbookError:
        return True
    return False


send("Broken.epub", b"not a zip")
ok("upload: a file that cannot be read is not kept", fails("Broken.epub") and not (web.BOOKS / "Broken").exists())
(web.BOOKS / "Own").mkdir()
(web.BOOKS / "Own" / "Own.epub").write_bytes(b"not a zip")
ok("upload: a file the user put there is left alone", fails("Own.epub") and (web.BOOKS / "Own" / "Own.epub").exists())
web.BOOKS = was

# two books somebody already has, matched sentence by sentence
import random
from kit import steps

rand = random.Random(7)
# Each paragraph carries its number in both languages, to see what was put beside what.
sizes = [rand.randint(3, 40) for _ in range(400)]
own = [f"Akapit {n}. " + "słowo " * size + "." for n, size in enumerate(sizes)]
other = [f"Paragraph {n}. " + "the word of " * max(1, int(size * rand.uniform(0.35, 0.55))) + "." for n, size in enumerate(sizes)]
other[100:102] = [" ".join(other[100:102])]  # two paragraphs made one
del other[200]  # one left out
(D / "pair-own.md").write_text("# Rozdział\n\n" + "\n\n".join(own), encoding="utf-8")
(D / "pair-en.md").write_text("A note from the translator, which the original does not have. " * 3
                              + "\n\n# Chapter\n\n" + "\n\n".join(other), encoding="utf-8")
made = reader.load(steps.read_pair(D / "pair-own.md", D / "pair-en.md"))
beside = [(re.findall(r"Akapit (\d+)\.", "".join(s[0] for s in b["s"])), re.findall(r"Paragraph (\d+)\.", "".join(s[1] for s in b["s"])))
          for c in made["chapters"] for b in c["blocks"]]
right = sum(len(set(there) & set(here)) for here, there in beside)
ok("pair: paragraphs of two books stand beside their own", right >= 390, right)
ok("pair: nothing of either book is lost",
   sum(len(a) for a, _ in beside) == 400 and sum(len(b) for _, b in beside) == 399, (sum(len(a) for a, _ in beside), sum(len(b) for _, b in beside)))
swapped = reader.load(steps.read_pair(D / "pair-en.md", D / "pair-own.md"))
ok("pair: the English one is the translation, in either order", swapped == made and swapped["to"] == "en")
try:
    steps.read_pair(D / "pair-en.md", D / "pair-en.md")
    ok("pair: the same book twice is refused", False)
except ebook.EbookError:
    ok("pair: the same book twice is refused", True)

# the links of the website's pages, on the kit's own server
import http.client, threading
from kit import web

with web.Server(("127.0.0.1", 0), web.Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for path, wanted in (("/reader/", (200, None)), ("/app/", (302, "/"))):
        asked = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        asked.request("GET", path)
        reply = asked.getresponse()
        got = (reply.status, reply.getheader("Location"))
        ok(f"kit serves {path}", got == wanted, got)
        asked.close()

    def get(path, **headers):
        asked = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        asked.request("GET", path, headers=headers)
        reply = asked.getresponse()
        found = reply.status, reply.read(), reply.getheader("Content-Type"), reply.getheader("Location")
        asked.close()
        return found

    # The reader's demo button asks for demo/ beside the page: without the slash that is elsewhere.
    ok("kit sends /reader on to /reader/", get("/reader?book=x")[::3] == (302, "/reader/?book=x"), get("/reader?book=x")[::3])
    demo = web.WEBSITE / "reader" / "demo"
    status, body, kind, _ = get("/reader/demo/kokoro-en.reader.json")
    ok("kit serves the demo book", status == 200 and body == (demo / "kokoro-en.reader.json").read_bytes(), status)
    sound = json.loads((demo / "kokoro-en.reader.json").read_text(encoding="utf-8"))["audio"]
    status, body, kind, _ = get(f"/reader/demo/{sound}", Range="bytes=0-99")
    ok("kit serves the demo's sound, in parts", (status, len(body), kind) == (206, 100, "audio/mp4"), (status, len(body), kind))
    for path in ("/reader/demo/", "/reader/demo/..", "/reader/demo/../index.html", "/reader/demo/%2e%2e%2findex.html",
                 "/reader/demo/..%5cindex.html", "/reader/demo/nothing.json"):
        ok(f"kit keeps to the demo folder: {path}", get(path)[0] == 404, get(path)[0])
    server.shutdown()

# how long things take: measured on this computer, remembered, and said before the work starts
from kit import eta

with tempfile.TemporaryDirectory() as d:
    real, eta.FILE = eta.FILE, Path(d) / "new" / "rates.json"
    for seconds, said in ((20, "under a minute"), (300, "about 5 min"), (3600, "about 1 h 0 min"), (7500, "about 2 h 5 min")):
        ok(f"time said: {seconds} s", eta.words(seconds) == said, eta.words(seconds))
    ok("time left, at the end", eta.left(50) == "about a minute left" and eta.left(600) == "about 10 min left", eta.left(50))
    ok("nothing measured: no guess", eta.estimate("audiobook", 1000) is None and eta.rates() == {})
    eta.record("audiobook", 100, 0.5)
    ok("too short to measure", eta.rates() == {})
    eta.record("audiobook", 3000, 100)
    ok("a measured speed gives the time", eta.estimate("audiobook", 60000) == 2000, eta.estimate("audiobook", 60000))
    eta.record("audiobook", 50, 5)
    ok("a short run does not undo a long one", eta.rates()["audiobook"] == 30, eta.rates())
    eta.record("audiobook", 1200, 60)
    ok("a newer long run counts", eta.rates()["audiobook"] == 20, eta.rates())
    for damaged in ("not json", "[1]", '{"audiobook": 5}', '{"audiobook": [0, 9]}'):
        eta.FILE.write_text(damaged, encoding="utf-8")
        ok(f"damaged speeds are ignored: {damaged}", eta.estimate("audiobook", 100) is None, eta.rates())
    coming = eta.Download()
    first, coming.since = coming.line(100, 1000), coming.since - 100
    second = coming.line(200, 1000)
    ok("download: no time before there is a speed", first == "10.0%", first)
    ok("download: time left", second == "20.0%  about 13 min left", second)
    eta.FILE = real

# what the page shows of what the scripts print
shown = web.Job.__new__(web.Job)
shown.note, shown.lines, shown.done, shown.total = "", [], 0, 0
for line, note in (
        ("3 of 3 passages to translate into English with the 1.8b model, about 2 h 5 min",
         "Loading the translation model · about 2 h 5 min in all"),
        ("Tale: 2 chapters, 90 words -> /a, b/tale.m4b, under a minute to make", "Reading the first pages aloud · under a minute in all"),
        ("Tale: 2 chapters, 90 words -> /a, b/tale.m4b", "Reading the first pages aloud"),
        ("[  1/9] One   0:01:00  about 1 h 4 min left", "About 1 h 4 min left"),
        ("downloading voices.bin  12.0%", "Downloading voices.bin – 12.0%"),
        ("downloading voices.bin  40.0%  about 3 min left", "Downloading voices.bin – 40.0% · about 3 min left"),
        ("55.0%  about a minute left", "Downloading voices.bin – 55.0% · about a minute left")):
    shown._read(line)
    ok(f"page shows: {line[:40]}", shown.note == note, shown.note)

# day and night: every page follows the system, has a switch, and takes its colours from the theme
from kit import voices
from kit.start import ROOT

site = ROOT / "website"
for name in ("index.html", "app/index.html", "reader/index.html"):
    text = (site / name).read_text(encoding="utf-8")
    ok(f"night: {name} has the switch", "theme.js\"></script>" in text and "data-night" in text)
ok("night: the voice list has the switch, and still stands alone",
   "data-night" in voices.page([]) and "books-theme" in voices.page([]) and "@SWITCH@" not in voices.page([]))
css = (site / "theme.css").read_text(encoding="utf-8")
ok("night: no part of a page is held in day colours", not re.search(r"\.(yellow|book)\b[^{}]*\{[^}]*color-scheme", css))
with web.Server(("127.0.0.1", 0), web.Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    asked = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    asked.request("GET", "/theme.js")
    ok("night: kit serves /theme.js", asked.getresponse().status == 200)
    asked.close()
    server.shutdown()

# the reader: turning the page while it reads takes the voice there (needs Node, as kit.same does)
if node := shutil.which("node"):
    page = (ROOT / "website" / "reader" / "index.html").read_text(encoding="utf-8")
    wanted = ("const synced=", "function seek(", "function turn(", "function voiceHere(", "const seen=", "function playFrom(", "$('#chapter').onchange=")
    lines = "\n".join(line for line in page.splitlines() if line.startswith(wanted))
    # Three pages of ten sentences, a second each; nobody reads the last page.
    stubs = """
const units=Array.from({length:30},(_,i)=>({at:i<20?i:null})),timed=[...Array(20).keys()],sections=[{from:0},{from:10},{from:20}];
const parts=[{}],off=[0],part=0,own=false,matched=false;let resume=0,range=[0,10],following=true;const audio={paused:false,currentTime:3},boxes={},$=s=>boxes[s]??={},note=()=>{},start=()=>{};
const show=u=>{const a=Math.floor(u/10)*10;range=[a,a+10]},out=[],see=()=>out.push([audio.currentTime,following]);
"""
    steps = """
turn(1);see();turn(-1);see();turn(1);turn(1);see();
audio.paused=true;audio.currentTime=3;show(0);turn(1);see();
audio.paused=false;$('#chapter').onchange({target:{value:'0'}});see();
$('#chapter').onchange({target:{value:'2'}});see();
console.log(JSON.stringify(out))
"""
    run = subprocess.run([node, "-e", stubs + lines + steps], capture_output=True, text=True, encoding="utf-8")
    got = json.loads(run.stdout) if run.returncode == 0 else run.stderr[-300:]
    want = [[10, True], [0, True], [10, False], [3, False], [0, True], [0, False]]
    for n, name in enumerate(("next page", "page back", "onto a page nobody reads", "while paused",
                              "choosing a chapter", "a chapter nobody reads")):
        ok(f"reader: the voice follows, {name}", isinstance(got, list) and got[n] == want[n], got)

# the audiobook's name says which language is read
from kit.languages import LANGUAGES
from kit.steps import sound_name

ok("names: the audiobook's says it is English",
   [sound_name(Path(n), s) for n, s in (("Tale.epub", False), ("Tale-en.epub", False), ("Tale.epub", True),
                                        ("Tale-en-sample.md", False), ("Tale-en-sample.md", True))]
   == ["Tale-en", "Tale-en", "Tale-en-sample", "Tale-en-sample", "Tale-en-sample"])

# the reader: an audiobook made elsewhere is matched to the text by its pauses
if node := shutil.which("node"):
    page = (ROOT / "website" / "reader" / "index.html").read_text(encoding="utf-8")
    code = page[page.index("// <match>"):page.index("function languageOf(")] + page[page.index("function languageOf("):].split("\n}\n")[0] + "\n}\n"
    steps = """
let seed=7;const rand=()=>(seed=seed*16807%2147483647)/2147483647;
const sizes=[],fresh=[],truth=[],pauses=[];let t=0.4;
for(let i=0;i<300;i++){sizes.push(20+Math.floor(rand()*150));fresh.push(i%4==0);
 const gap=fresh[i]?0.9:0.4;pauses.push([t,i?gap:0.4,i?gap:1]);truth.push(t);
 const long=sizes[i]*0.065*(0.85+rand()*0.3);
 if(sizes[i]>60)pauses.push([t+long/2+0.2,0.2,0.2]);
 t+=long+(sizes[i]>60?0.2:0)+((i+1)%4?0.4:0.9);}
const worst=(got,from,to)=>Math.max(...got.slice(from,to).map((x,i)=>x==null?999:Math.abs(x-truth[from+i])));
const whole=match(sizes,fresh,pauses,t,[]);
// only the first third of the audio
const cut=pauses.findIndex(p=>p[0]>=truth[100]),part=match(sizes,fresh,pauses.slice(0,cut),truth[100],[]);
// a wrong guess put right by the listener
const j=pauses.findIndex(p=>p[0]==truth[150]),fixed=match(sizes,fresh,pauses,t,[[150,j]]);
const sound=hiss=>new Float32Array(8000*6).map((_,i)=>{const s=i/8000;return (s<1||s>3&&s<3.5?0:Math.sin(i))+hiss*Math.sin(i*7.1)});
const pcm=sound(0),none=match([10,30,60],[1,0,0],[[0,0,1]],100,[]);
// troubles real audiobooks have: the share of 400 sentences found within 1.5 s
const share=({lr=.065,drift=0,merged=0,intro=0,outro=0})=>{let s=7;const r=()=>(s=s*16807%2147483647)/2147483647;
 const size=[],head=[],ps=[[0,0,1]],real=[];let at=0,pace=lr;
 const talk=sec=>{for(let a=0;a<sec;){const l=2+r()*4,g=.5;ps.push([at+=g,g,.6]);at+=l;a+=l}};
 if(intro){at=1;talk(intro)}
 for(let i=0;i<400;i++){size.push(10+Math.floor(r()*r()*220));head.push(i%4==0);if(i%80==0)pace=lr*(1+drift*(r()*2-1));
  const gap=i?(head[i]?.6+r()*.5:.25+r()*.3):intro?1.5:0;
  if(i?r()>=merged:intro){at+=gap;ps.push([at,gap,gap])}else at+=i?.05:0;
  real.push(at);at+=size[i]*pace*(.85+r()*.3)}
 if(outro){at+=1.5;ps.push([at,1.5,1.5]);talk(outro)}
 const got=match(size,head,ps,at,[]);return got.filter((x,i)=>x!=null&&Math.abs(x-real[i])<1.5).length/400};
const hard=[share({drift:.15}),share({merged:.3}),share({intro:120}),share({outro:60}),share({lr:.045})];
console.log(JSON.stringify([worst(whole,0,300),worst(part,0,95),part.slice(110).every(x=>x==null),fixed[150]==truth[150],pausesOf(pcm,8000).pauses.map(p=>p[0]),
 ['book-pl.m4b','book-en-sample.mp3','Book-fr 03.mp3','book-zh-Hant.m4b','the-end.mp3','book.m4b'].map(languageOf),
 paceOf('\u79c1\u306f\u5148\u751f')[0]>paceOf('Teacher')[0],pausesOf(sound(.15),8000).pauses.map(p=>p[0]),none,hard]))
"""
    run = subprocess.run([node, "-e", code + steps], capture_output=True, text=True, encoding="utf-8")
    got = json.loads(run.stdout) if run.returncode == 0 else run.stderr[-300:]
    fine = isinstance(got, list)
    ok("match: every sentence found near where it is read", fine and got[0] < 1, got)
    ok("match: audio of only the start of the book", fine and got[1] < 2 and got[2], got)
    ok("match: a place the listener gave is kept", fine and got[3], got)
    ok("match: pauses are found in the sound", fine and got[4] == [1, 3.5], got)
    ok("match: and under a hiss", fine and got[7] == [1, 3.5], got)
    ok("match: with no pauses, time goes by length", fine and got[8] == [0, 10, 40], got)
    for n, (what, least) in enumerate((("a narrator who speeds up and slows down", .97), ("sentences run together", .85),
                                       ("two minutes of other talk first", .97), ("other talk after the book", .95),
                                       ("a fast narrator", .97))):
        ok(f"match: {what}", fine and got[9][n] >= least, got)
    ok("match: the language is read from the file's name", fine and got[5] == ["pl", "en", "fr", "zh-Hant", "", ""], got)
    ok("match: Japanese is expected to take longer for each sign", fine and got[6], got)
    listed_codes = re.search(r"const CODES=new Set\('([^']+)'", page)[1].split()
    ok("match: the reader knows every language's code", set(listed_codes) == set(LANGUAGES.values()))

# every voice can still be followed: their real pauses, replayed (python -m kit.voice_timing)
from kit import voice_timing
from kit.narrate.models import _VOICES_FILE
from kit.voices import GRADES, SUGGESTED

recorded = voice_timing.load()
voiced = recorded["voices"]
ok("voices: recorded from the voice file in use", recorded.get("file") == list(_VOICES_FILE),
   "run python -m kit.voice_timing")
ok("voices: every one is recorded", voiced and set(GRADES) <= set(voiced), sorted(set(GRADES) - set(voiced)))
wrong = {name: said for name, voice in voiced.items() if (said := voice_timing.troubles(voice))}
ok("voices: sentences are found in each", set(wrong) <= voice_timing.WEAK, wrong)
ok("voices: the weak ones listed are still weak", voice_timing.WEAK <= set(wrong), voice_timing.WEAK - set(wrong))
ok("voices: none suggested is weak", not voice_timing.WEAK & set(SUGGESTED) and not set(wrong) & set(SUGGESTED), wrong)

# the same voices in an audiobook without its times, matched by the reader
if (node := shutil.which("node")) and voiced:
    page = (ROOT / "website" / "reader" / "index.html").read_text(encoding="utf-8")
    code = page[page.index("// <match>"):page.index("function languageOf(")]
    said = sentences(voice_timing.TEXT)
    takes = {name: [v["joined"]["length"], v["joined"]["pauses"], v["joined"]["true"]] for name, v in voiced.items()}
    steps = """
const {sizes,takes}=JSON.parse(require('fs').readFileSync(0,'utf8')),out={};
const off=(length,quiet,times)=>{const pcm=new Float32Array(Math.round(length*8000)).map((_,i)=>.3*Math.sin(i*.15));
 for(const [a,b] of quiet)pcm.fill(0,Math.round(a*8000),Math.round(b*8000));
 const got=match(sizes,sizes.map((_,i)=>i==0),pausesOf(pcm,8000).pauses,length,[]);
 return times.filter((t,i)=>got[i]!=null&&Math.abs(got[i]-t)<=1.5).length};
for(const [name,[a,b,c]] of Object.entries(takes))out[name]=off(a,b,c);
console.log(JSON.stringify(out))
"""
    run = subprocess.run([node, "-e", code + steps], capture_output=True, text=True, encoding="utf-8",
                         input=json.dumps({"sizes": [len(s) for s in said], "takes": takes}))
    got = json.loads(run.stdout) if run.returncode == 0 else run.stderr[-300:]
    far = {n: v for n, v in got.items() if v < 9} if isinstance(got, dict) else None
    ok("voices: the reader follows each without times", far is not None and set(far) <= voice_timing.READER_WEAK
       and not set(far) & set(SUGGESTED), far if far is not None else got)

# Bella is the voice when none is chosen, and the website has a short clip of every English one
from kit import browser
from kit.narration import DEFAULT_VOICE
from kit.narrate.config import Settings

ok("voices: Bella unless another is chosen", DEFAULT_VOICE == SUGGESTED[0] == Settings().voice == "af_bella")
offered = browser.library()["voices"]
clips = [ROOT / "website" / "app" / v["sample"] if v["sample"] else None for v in offered]
ok("voices: the website has a sample of each", len(offered) == 28 and all(c and c.is_file() for c in clips),
   [v["id"] for v, c in zip(offered, clips) if not (c and c.is_file())])
ok("voices: the samples are small", sum(c.stat().st_size for c in clips if c and c.is_file()) < 1_500_000)

print(f"\n{len(failed)} failed" if failed else "\nall passed")
sys.exit(bool(failed))
