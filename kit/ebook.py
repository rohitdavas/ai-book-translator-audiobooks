"""Any ebook -> Markdown with one `# ` heading per chapter.

Markdown is the meeting point: every format is turned into it, and the
narrator only ever reads Markdown.

    .md .markdown          as is
    .txt                   chapter lines ("Chapter 1", "PART II") become headings
    .epub                  chapters from the book's own table of contents
    .html .htm .xhtml      headings kept
    .pdf                   text PDFs only; chapters from bookmarks
    .docx .odt .rtf .fb2   through pandoc, which setup installs
    .mobi .azw3 .azw       unpacked as an EPUB; DRM-free files only
"""

from __future__ import annotations

import contextlib
import html as html_lib
import io
import json
import posixpath
import re
import subprocess
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from lxml import etree
from markdownify import markdownify


_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬆ": "st"})


class EbookError(Exception):
    """The file cannot be read, with a reason worth showing the user."""


@dataclass
class Book:
    markdown: str
    title: str | None = None
    author: str | None = None
    cover: bytes | None = None


PANDOC = {".docx": "docx", ".odt": "odt", ".rtf": "rtf", ".fb2": "fb2"}
WITHOUT_PANDOC = {".docx"}  # Also read, more simply, where pandoc cannot run: in a web page.
KINDLE = {".mobi", ".azw3", ".azw"}
SUPPORTED = (".md", ".markdown", ".txt", ".epub", ".html", ".htm", ".xhtml", ".pdf",
             *PANDOC, *sorted(KINDLE))


def load(path: Path, toc_depth: int = 2) -> Book:
    try:
        book = _load(path, toc_depth)
    except (EbookError, OSError, MemoryError):
        raise
    except Exception as exc:  # A damaged file can break its reader in any way.
        if type(exc).__name__ == "DependencyError":  # pypdf, for the newer PDF locks.
            raise EbookError("this PDF is locked in a way that cannot be opened here; "
                             "print it to a new PDF and use that") from exc
        raise _damaged(path) from exc
    # Invisible characters: a NUL ends the sentence early for the voice, and soft
    # hyphens and zero-width marks split words.
    book.markdown = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b\u2060\ufeff]", "",
                           book.markdown.replace("\r\n", "\n").replace("\r", "\n")).translate(_LIGATURES)
    return book


def _damaged(path: Path) -> EbookError:
    return EbookError(f"this file is damaged, or is not really a {path.suffix.lower()} file")


def _load(path: Path, toc_depth: int) -> Book:
    ext = path.suffix.lower()
    if ext in (".md", ".markdown", ".txt", ".html", ".htm", ".xhtml", ".rtf"):
        start = path.read_bytes()[:4000]
        odd = sum(byte < 32 and byte not in b"\t\n\f\r\x1b" for byte in start)
        if ((odd > 0.05 * len(start) and start[:2] not in (b"\xff\xfe", b"\xfe\xff"))
                or (ext == ".rtf" and start and not start.lstrip().startswith(b"{\\rtf"))):
            raise _damaged(path)
    if ext in (".md", ".markdown"):
        return _from_markdown(_read_text(path))
    if ext == ".txt":
        return Book(text_to_markdown(_read_text(path)))
    if ext == ".epub":
        return _headed(_from_epub(path, toc_depth))
    if ext in (".html", ".htm", ".xhtml"):
        return _headed(_from_html(path.read_bytes()))
    if ext == ".pdf":
        return _from_pdf(path)
    if ext in PANDOC:
        return _headed(_from_pandoc(path, PANDOC[ext]))
    if ext in KINDLE:
        return _headed(_from_kindle(path, toc_depth))
    raise EbookError(f"cannot read {ext or 'this file'}; supported: {' '.join(SUPPORTED)}")


def _headed(book: Book) -> Book:
    """A file with no headings at all may still name its chapters, on lines of their own:
    a Word file typed without styles, say."""
    if not re.search(r"(?m)^#{1,2} ", book.markdown):
        found = text_to_markdown(book.markdown)
        if re.search(r"(?m)^# ", found):
            book.markdown = found
    return book


def _core(path: Path) -> dict[str, str]:
    """Title and author as a Word or OpenDocument file's properties have them."""
    try:
        with zipfile.ZipFile(path) as zf:
            name = next(n for n in ("docProps/core.xml", "meta.xml") if n in zf.namelist())
            return {el.tag.rsplit("}", 1)[-1]: " ".join((el.text or "").split())
                    for el in _parse_xml(zf.read(name)).iter(etree.Element)}
    except (zipfile.BadZipFile, StopIteration, etree.XMLSyntaxError):
        return {}


def _from_pandoc(path: Path, kind: str) -> Book:
    try:
        import pypandoc
    except ImportError:
        if path.suffix.lower() not in WITHOUT_PANDOC:
            raise EbookError(f"{path.suffix} files cannot be read here") from None
        return _from_word(path)

    tool = pypandoc.get_pandoc_path()

    def run(*args: str) -> bytes:
        done = subprocess.run([tool, "-f", kind, *args, str(path)], capture_output=True)
        if done.returncode:
            raise ValueError(done.stderr.decode(errors="replace").strip()[-300:])
        return done.stdout

    book = _from_html(run("-t", "html"))
    about = json.loads(run("-t", "json"))["meta"]

    def words(node) -> str:
        if isinstance(node, list):
            return "".join(map(words, node))
        kind, inside = node.get("t"), node.get("c")
        if kind in ("Str", "MetaString"):
            return inside
        return " " if kind in ("Space", "SoftBreak") else words(inside) if isinstance(inside, list) else ""

    core = _core(path) if kind in ("docx", "odt") else {}
    book.title = words(about.get("title", [])) or core.get("title") or None
    author = about.get("author", {})
    first = author["c"][0] if author.get("t") == "MetaList" and author["c"] else author
    book.author = words(first or []) or core.get("creator") or core.get("initial-creator") or None
    return book


def _from_word(path: Path) -> Book:
    """The words of a Word file: headings, paragraphs, lists and tables, as HTML."""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        body = _parse_xml(zf.read("word/document.xml")).find("{*}body")
        styles = _parse_xml(zf.read("word/styles.xml")) if "word/styles.xml" in names else etree.Element("none")
        about = _parse_xml(zf.read("docProps/core.xml")) if "docProps/core.xml" in names else etree.Element("none")

    def value(el, *steps: str) -> str:
        for step in steps:
            el = el.find(f"{{*}}{step}") if el is not None else None
        return next((v for k, v in el.attrib.items() if k.endswith("}val")), "") if el is not None else ""

    level = {}  # Of heading styles, whatever language their names are in.
    for style in styles.iterfind("{*}style"):
        key = next((v for k, v in style.attrib.items() if k.endswith("}styleId")), "")
        name = value(style, "name").lower()
        depth = value(style, "pPr", "outlineLvl")
        if found := re.fullmatch(r"heading (\d)", name):
            level[key] = int(found[1])
        elif depth.isdigit() and int(depth) < 6:
            level[key] = int(depth) + 1
        elif name in ("title", "subtitle", "author", "date"):
            level[key] = 0

    def words(paragraph) -> str:
        out = []
        for el in paragraph.iter("{*}t", "{*}br", "{*}tab", "{*}noBreakHyphen"):
            if any(up.tag.rsplit("}", 1)[-1] in ("del", "txbxContent") for up in el.iterancestors()):
                continue
            kind = el.tag.rsplit("}", 1)[-1]
            out.append(html_lib.escape(el.text or "") if kind == "t" else {"br": "<br/>", "tab": " "}.get(kind, "-"))
        return "".join(out)

    out, title = [], None

    def add(blocks) -> None:
        nonlocal title
        for el in blocks:
            kind = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
            if kind == "p":
                text, style = words(el), value(el, "pPr", "pStyle")
                if not text.strip():
                    continue
                if level.get(style) == 0:  # The title page, which is not a chapter.
                    title = title or (html_lib.unescape(text) if not out else None)
                    continue
                numbered = el.find("{*}pPr/{*}numPr") is not None and not level.get(style)
                tag = f"h{level[style]}" if level.get(style) else "li" if numbered else "p"
                out.append(f"<ul><li>{text}</li></ul>" if numbered else f"<{tag}>{text}</{tag}>")
            elif kind == "tbl":
                rows = ("".join(f"<td>{' '.join(words(p) for p in cell.iterfind('{*}p'))}</td>" for cell in row.iterfind("{*}tc"))
                        for row in el.iterfind("{*}tr"))
                out.append(f"<table>{''.join(f'<tr>{row}</tr>' for row in rows)}</table>")
            elif kind in ("sdt", "sdtContent", "smartTag"):
                add(el)

    add(body)
    book = _from_html(f"<html><body>{''.join(out)}</body></html>".encode())
    core = {el.tag.rsplit("}", 1)[-1]: " ".join((el.text or "").split()) for el in about}
    book.title, book.author = core.get("title") or title, core.get("creator") or None
    return book


def _from_kindle(path: Path, toc_depth: int) -> Book:
    """Unpack it. Newer files hold a whole EPUB, older ones the pieces of one."""
    from loguru import logger
    from mobi.kindleunpack import unpackBook

    logger.remove()
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        try:
            unpackBook(str(path), tmp, epubver="A")
        except Exception as exc:  # The unpacker raises all sorts of things.
            if "encrypt" in str(exc).lower() or "drm" in str(exc).lower():
                raise EbookError("this book is DRM-protected; it needs a DRM-free copy") from None
            raise
        if epub := next(Path(tmp).glob("mobi8/*.epub"), None):
            return _from_epub(epub, toc_depth)
        folder = Path(tmp) / "mobi7"
        package = next(folder.glob("*.opf"), None)
        if package is None:
            if pdf := next(Path(tmp).glob("*.pdf"), None):
                return _from_pdf(pdf)
            raise EbookError("no text found in this Kindle file")
        epub = Path(tmp) / "old.epub"
        with zipfile.ZipFile(epub, "w") as archive:
            archive.writestr("META-INF/container.xml",
                             f'<container><rootfiles><rootfile full-path="{package.name}"/>'
                             "</rootfiles></container>")
            for file in folder.rglob("*"):
                if file.is_file():
                    archive.write(file, file.relative_to(folder).as_posix())
        book = _from_epub(epub, toc_depth)
    # Old files carry their contents page as ordinary text at the end.
    titles = {re.sub(r"\W+", "", line).lower() for line in re.findall(r"(?m)^#+ (.*)", book.markdown)}
    blocks = re.split(r"\n\s*\n", book.markdown)
    end = len(blocks)
    while end and re.sub(r"\W+", "", blocks[end - 1]).lower() in titles | {"tableofcontents", "contents"}:
        end -= 1
    if any("contents" in block.lower() for block in blocks[end:]):
        book.markdown = "\n\n".join(blocks[:end])
    return book


def _read_text(path: Path) -> str:
    return _decode(path.read_bytes())


_CYRILLIC = "абвгдежзийклмнопрстуфхцчшщъыьэюяёіїєґўђјљњћџѓѕќ"
_LETTERS = [  # (encoding, the letters beyond a-z in one language or a few that share them)
    ("cp1252", "àâæçéèêëîïôœùûü"), ("cp1252", "äöüß"), ("cp1252", "áéíñóúüçàèìòùïºª"),
    ("cp1252", "áâãàçéêíóôõúü"), ("cp1252", "åäöéæøü"), ("cp1252", "áðéíóúýþæö"),
    ("cp1250", "ąćęłńóśźż"), ("cp1250", "áäčďéěíĺľňóôŕřšťúůýž"), ("cp1250", "áéíóöőúüű"),
    ("cp1250", "ăâîşţ"), ("cp1250", "čćđšž"), ("cp1254", "çğıiöşüâîû"), ("cp1257", "ąčęėįšųūžāēģīķļņõäöü"),
    ("cp1251", _CYRILLIC), ("koi8-r", _CYRILLIC), ("cp1253", "αβγδεζηθικλμνξοπρστυφχψωςάέήίόύώϊϋΐΰ"),
    ("cp1255", "אבגדהוזחטיךכלםמןנסעףפץצקרשת"), ("cp1256", "ءآأؤإئابةتثجحخدذرزسشصضطظعغفقكلمنهوىيپچژگک"),
]


def _decode(raw: bytes, named: str = "") -> str:
    """UTF-8, else the encoding the file names, else a good guess: older foreign
    books come in Polish, Russian or Japanese encodings."""
    named = {"shift_jis": "cp932", "gb2312": "gb18030"}.get(named.lower().replace("-", "_"), named)
    for encoding in ("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", named):
        with contextlib.suppress(UnicodeDecodeError, LookupError):
            return raw.decode(encoding)
    if named:
        with contextlib.suppress(LookupError):
            return raw.decode(named, errors="replace")
    import charset_normalizer

    guess = str(charset_normalizer.from_bytes(raw[:200_000]).best() or "")
    if len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", guess)) > 0.2 * len(guess) > 0:
        return raw.decode(charset_normalizer.from_bytes(raw[:200_000]).best().encoding, errors="replace")

    # One byte per letter: the right encoding turns the bytes into letters that
    # one language really uses together.
    def fit(encoding: str, letters: str) -> float:
        text = raw[:200_000].decode(encoding, errors="replace")
        special = [c for c in text if c > "\x7f" and c not in "«»“”„‘’‚–—…¿¡°§ \xa0"]
        known = sum(c.lower() in letters for c in special)
        return (known + 0.1 * sum(c.islower() for c in special)) / max(1, len(special))

    return raw.decode(max(_LETTERS, key=lambda pair: fit(*pair))[0], errors="replace")


def _from_markdown(text: str) -> Book:
    book = Book(text)
    front = re.match(r"---\n(.*?)\n(?:---|\.\.\.)\n", text, re.DOTALL)
    if front:
        for key in ("title", "author"):
            found = re.search(rf"^{key}:\s*(.+)$", front[1], re.MULTILINE)
            if found:
                value = found[1].strip()
                with contextlib.suppress(ValueError):  # Quoted, perhaps with \" inside.
                    value = str(json.loads(value)) if value.startswith('"') else value
                setattr(book, key, value.strip("\"'"))
    return book


# --- plain text ---------------------------------------------------------------

_NUMBER_WORDS = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
                 "fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty")
_ENGLISH_CHAPTER = (
    rf"(?:chapter|part|book)\s+(?:\d+|[ivxlc]+|(?:{_NUMBER_WORDS})(?:[- ]\w+)?)\b.{{0,70}}"
    r"|(?:prologue|epilogue|introduction|foreword|preface|afterword|conclusion)[.:]?")
_CHAPTER_WORDS = (  # The same in other languages, so their plain-text books get chapters too.
    "kapitel|teil|buch|chapitre|partie|livre|tome|cap[ií]tulo|capitolo|capitol(?:ul)?|parte|libro|livro|"
    "rozdział|część|tom|księga|kapitola|část|díl|časť|poglavlje|poglavje|dio|hoofdstuk|deel|boek|del|bok|"
    "глава|часть|книга|том|розділ|частина|част|дел|поглавље|κεφάλαιο|μέρος|bab|bagian|chương|phần|"
    "الفصل|الباب|فصل|بخش|פרק|חלק|अध्याय|भाग|অধ্যায়|பகுதி|அத்தியாயம்|บทที่")
_CHAPTER_LINE = re.compile(
    rf"^(?:{_ENGLISH_CHAPTER}"
    # "Rozdział 4 ...", or "Rozdział pierwszy" with nothing but a title behind a mark.
    rf"|(?:{_CHAPTER_WORDS})\s+(?:(?:\d+|[ivxlc]+)\b.{{0,90}}|[^\W\d_]+(?:\s*[.:–—-].{{0,90}})?)"
    r"|(?:\d+|[ivxlc]+)\.?\s+(?:fejezet|rész|bölüm|luku|osa|skyrius|nodaļa|peatükk|kapitola|rozdział|kapitel)\b.{0,90}"
    r"|第\s*[\d０-９一二三四五六七八九十百〇零两]+\s*[章部回節节編编卷話话].{0,40}"
    r"|제?\s*\d+\s*[장부편](?:\W.{0,40})?"
    r"|prolog(?:ue|o|i)?|epilog(?:ue|o|i)?|wstęp|einleitung|vorwort|nachwort|préface|introducción|пролог|эпилог|предисловие"
    r")$", re.IGNORECASE)


def text_to_markdown(text: str) -> str:
    """Promote chapter lines standing alone between blank lines to headings."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Project Gutenberg's own words before and after the book.
    if start := re.search(r"(?m)^\*\*\* ?START OF TH(?:E|IS) PROJECT GUTENBERG.*$", text):
        text = text[start.end():]
    if end := re.search(r"(?m)^\*\*\* ?END OF TH(?:E|IS) PROJECT GUTENBERG.*$", text):
        text = text[:end.start()]
    lines = _spaced([line.strip() for line in text.split("\n")])
    alone = [i for i, line in enumerate(lines) if line and (i == 0 or not lines[i - 1])
             and (i + 1 == len(lines) or not lines[i + 1])]
    chapters = {i for i in alone if _CHAPTER_LINE.match(lines[i].strip("*"))}
    chapters |= _numbered(lines, alone)
    # "CHAPTER I." with its title on the line below.
    titles = {i: i + 1 for i in range(len(lines) - 1)
              if (i == 0 or not lines[i - 1]) and _CHAPTER_LINE.match(lines[i]) and 0 < len(lines[i + 1]) <= 60
              and (i + 2 == len(lines) or not lines[i + 2]) and not lines[i + 1].endswith((",", ";", "?", "!"))}
    chapters |= set(titles)
    if not chapters:
        chapters = _capitals(lines, alone)
    out = []
    for i, line in enumerate(lines):
        if i in titles.values():
            continue
        if i in chapters:
            line = line.strip("*")
            if i in titles:
                line = f"{line.rstrip('.:')}: {lines[titles[i]]}"
            line = f"\n# {line}\n"
        out.append(line)
    return "\n".join(out)


def _spaced(lines: list[str]) -> list[str]:
    """A file with no empty lines: give chapter lines their own, and where lines are long,
    each is a paragraph."""
    full = sorted(len(line) for line in lines if line)
    if len(full) < 8 or len(lines) - len(full) > 0.02 * len(lines):
        return lines
    long = full[len(full) // 2] > 100
    out: list[str] = []
    for line in lines:
        heading = len(line) <= 60 and _CHAPTER_LINE.match(line)
        out += ["", line, ""] if heading else [line, ""] if long else [line]
    return [line for i, line in enumerate(out) if line or (i and out[i - 1])]


def _capitals(lines: list[str], alone: list[int]) -> set[int]:
    """Chapters marked only by a title in capitals."""
    run = [i for i in alone if 1 < len(lines[i]) <= 60 and lines[i].isupper()
           and not lines[i].endswith((",", ";", ".", "!", "?"))]
    return set(run) if len(run) >= 3 and _long_apart(run, lines) else set()


def _long_apart(run: list[int], lines: list[str]) -> bool:
    """Is there a chapter's worth of text after most of these lines?"""
    words = [len(" ".join(lines[a:b]).split()) + len("".join(lines[a:b])) // 20
             for a, b in zip(run, [*run[1:], len(lines)])]
    return sorted(words)[len(words) // 2] > 150


def _numbered(lines: list[str], alone: list[int]) -> set[int]:
    """Chapters marked only by a number: "II. The Sign", "3", "IV". They must
    count up from one, with real text between them, or they are something else."""
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    runs: list[list[int]] = []
    count = 0
    for i in alone:
        found = re.match(r"(\d{1,3}|[IVXLC]{1,8})(?:[.):]?$|[.):]\s+\S.{0,90}$)", lines[i])
        if not found:
            continue
        if found[1].isdigit():
            number = int(found[1])
        else:
            digits = [values[c] for c in found[1]]
            number = sum(-a if a < b else a for a, b in zip(digits, [*digits[1:], 0]))
        if number == 1:
            runs.append([i])
            count = 1
        elif runs and number == count + 1:
            runs[-1].append(i)
            count = number
    kept: set[int] = set()
    for run in runs:
        if len(run) >= 3 and _long_apart(run, lines):
            kept.update(run)
    return kept


# --- HTML -----------------------------------------------------------------------

_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = _HEADINGS | {"p", "div", "section", "article", "blockquote", "ul", "ol", "table",
                       "header", "figure", "pre", "hr"}


def _from_html(raw: bytes) -> Book:
    root = _parse_html(raw)
    about = {(m.get("name") or m.get("property") or "").lower(): (m.get("content") or "").strip()
             for m in root.iter("meta")}
    name = root.find(".//head/title")
    title = about.get("dc.title") or about.get("dcterms.title") or (_text(name) if name is not None else "")
    author = about.get("dc.creator") or about.get("dcterms.creator") or about.get("author")

    # Chapters are the first heading level used more than once: a page often has
    # one <h1> for the book and starts its chapters at <h2> or lower.
    levels = Counter(int(el.tag[1]) for el in root.iter(*_HEADINGS))
    chapter = min((level for level, count in levels.items() if count > 1), default=1)
    for el in root.iter(*_HEADINGS):
        el.tag = f"h{max(1, int(el.tag[1]) - chapter + 1)}"
    return Book(_html_to_markdown(root), title or None, author or None)


def _parse_html(raw: bytes) -> etree._Element:
    """Parse (X)HTML into a tree with no namespaces.

    XML first: EPUB pages are XHTML, and an HTML parser reads `<a id="x"/>` as
    a tag that never closes.
    """
    def named_entity(m: re.Match[bytes]) -> bytes:
        name = m[1].decode()
        if name in ("amp", "lt", "gt", "quot", "apos"):
            return m[0]
        char = html_lib.unescape(f"&{name};")
        return m[0] if char.startswith("&") else "".join(f"&#{ord(c)};" for c in char).encode()

    root = None
    if raw.lstrip()[:5] == b"<?xml" or b"http://www.w3.org/1999/xhtml" in raw[:2000]:
        try:
            root = etree.fromstring(
                re.sub(rb"&([A-Za-z][A-Za-z0-9]*);", named_entity, raw),
                etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
        except etree.XMLSyntaxError:
            root = None
    if root is None:
        named = re.search(rb"""(?:charset|encoding)\s*=\s*["']?([\w.:-]+)""", raw[:3000])
        text = re.sub(r"^\s*<\?xml[^>]*>", "", _decode(raw, named[1].decode() if named else ""))
        # An HTML parser would leave these open and nest the rest of the book in them.
        text = re.sub(r"</?mbp:pagebreak[^>]*>", "", text)
        text = re.sub(r"<(a|span|i|b)(\s[^<>]*)?/>", r"<\1\2></\1>", text)
        root = etree.fromstring(text.encode(), etree.HTMLParser(encoding="utf-8", huge_tree=True))
    if root is None:
        return etree.Element("html")
    for el in root.iter(etree.Element):
        el.tag = re.split("[}:]", el.tag)[-1].lower()  # QName refuses Kindle's "mbp:pagebreak".
    return root


def _drop(el: etree._Element) -> None:
    """Remove an element but keep the text that follows it."""
    parent, tail = el.getparent(), el.tail
    if parent is None:
        return
    if tail:
        before = el.getprevious()
        if before is not None:
            before.tail = (before.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(el)


def _text(el: etree._Element) -> str:
    return " ".join(" ".join(el.itertext(etree.Element)).split())


def _heading_text(el: etree._Element) -> str:
    """With a colon between stacked lines: "Part One: The Return"."""
    parts = [" ".join(part.split()) for part in el.itertext(etree.Element)]
    parts = [part for part in parts if part]
    children = [child for child in el if isinstance(child.tag, str)]
    stacked = any(child.tag == "br" for child in children) or (
        children and children[0].tag == "span" and not (el.text or "").strip()
        and children[0].tail and children[0].tail[0].isupper())  # No space: styled as its own line.
    return f"{parts[0].rstrip(':. ')}: {' '.join(parts[1:])}" if stacked and len(parts) > 1 else _text(el)


def _clean(root: etree._Element) -> None:
    """Take out what should not be read aloud: footnote markers, scripts, images."""
    for el in list(root.iter(etree.Element)):
        kind = " ".join(v for k, v in el.attrib.items()
                        if k.rsplit("}", 1)[-1] in ("type", "role", "epub:type")).lower()
        marker = re.fullmatch(r"[\[(]?[\d*†‡§]{1,4}[\])]?", _text(el))
        if (el.tag in {"script", "style", "nav", "svg", "img", "head", "math",
                          "rt", "rp"}  # The last two spell out how Japanese or Chinese is said.
                or "noteref" in kind or "pagebreak" in kind
                or (el.tag == "aside" and "note" in kind)
                or (marker and el.tag == "sup")
                or (marker and el.tag == "a" and el.get("href") and "#" in el.get("href", ""))):
            _drop(el)


def _html_to_markdown(root: etree._Element) -> str:
    _clean(root)
    text = markdownify(
        etree.tostring(root, encoding="unicode", method="html"),
        heading_style="ATX", bullets="-", strip=["a"],
        escape_asterisks=False, escape_underscores=False, escape_misc=False)
    # Pages that separate paragraphs with bare line breaks, as Japanese ones do.
    text = re.sub(r"[ \t]*\n(?=\u3000)", "\n\n", text)
    text = re.sub(r"(?m)^(.{160,}?)[ ]{2,}\n(?=.{40})", r"\1\n\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- EPUB -----------------------------------------------------------------------

def _from_epub(path: Path, toc_depth: int) -> Book:
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise EbookError("not a valid EPUB (it should be a zip archive)") from None
    with archive as zf:
        names = set(zf.namelist())
        # encryption.xml may list only obfuscated fonts, which do not matter.
        if "META-INF/encryption.xml" in names and "META-INF/rights.xml" in names:
            raise EbookError("this EPUB is DRM-protected; it needs a DRM-free copy")
        try:
            opf_path = _parse_xml(zf.read("META-INF/container.xml")).find(
                ".//{*}rootfile").get("full-path")
            opf = _parse_xml(zf.read(opf_path))
        except (KeyError, AttributeError, etree.XMLSyntaxError):
            raise EbookError("this EPUB is damaged: no readable package file") from None
        base = posixpath.dirname(opf_path)

        def resolve(href: str, start: str = base) -> str:
            return posixpath.normpath(posixpath.join(start, unquote(href)))

        items = {i.get("id"): i for i in opf.iterfind(".//{*}manifest/{*}item")}
        spine = [resolve(items[r.get("idref")].get("href"))
                 for r in opf.iterfind(".//{*}spine/{*}itemref")
                 if r.get("idref") in items and r.get("linear") != "no"]
        spine = [name for name in spine if name in names]

        nav = next((resolve(i.get("href")) for i in items.values()
                    if "nav" in (i.get("properties") or "").split()), None)
        ncx = next((resolve(i.get("href")) for i in items.values()
                    if i.get("media-type") == "application/x-dtbncx+xml"), None)
        toc: list[tuple[str, str, str]] = []
        if nav in names:
            toc = _read_nav(zf.read(nav), posixpath.dirname(nav), resolve, toc_depth)
        if not toc and ncx in names:
            toc = _read_ncx(zf.read(ncx), posixpath.dirname(ncx), resolve, toc_depth)

        pages = []
        for name in spine:
            if name == nav:
                continue
            root = _parse_html(zf.read(name))
            entries = [(frag, label) for file, frag, label in toc if file == name]
            heading = next((_heading_text(h) for h in root.iter(*_HEADINGS) if _text(h)), None)
            if heading:  # Some contents list bare file names, "part1", where the page has the title.
                entries = [(frag, heading if not frag and label == posixpath.splitext(posixpath.basename(name))[0]
                            else label) for frag, label in entries]
            links = [_text(a) for a in root.iter("a") if a.get("href")]
            if not entries and len(links) > 1 and sum(map(len, links)) > 0.6 * len(_text(root.find(".//body"))):
                continue  # A contents page.
            _mark_chapters(root, entries, demote=bool(toc))
            pages.append(_html_to_markdown(root))

        def meta(tag: str) -> str | None:
            el = opf.find(f".//{{http://purl.org/dc/elements/1.1/}}{tag}")
            return " ".join(el.text.split()) if el is not None and el.text else None

        cover_id = next((m.get("content") for m in opf.iterfind(".//{*}metadata/{*}meta")
                         if m.get("name") == "cover"), None)
        cover = next((resolve(i.get("href")) for key, i in items.items()
                      if "cover-image" in (i.get("properties") or "").split()
                      or (key == cover_id and "image" in (i.get("media-type") or ""))), None)
        return Book("\n\n".join(p for p in pages if p), meta("title"), meta("creator"),
                    zf.read(cover) if cover in names else None)


def _parse_xml(raw: bytes) -> etree._Element:
    return etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))


def _split_href(href: str, start: str, resolve) -> tuple[str, str]:
    file, _, frag = href.partition("#")
    return resolve(file, start), unquote(frag)


def _read_nav(raw: bytes, start: str, resolve, depth: int) -> list[tuple[str, str, str]]:
    root = _parse_html(raw)
    navs = list(root.iter("nav"))
    toc = next((n for n in navs if "toc" in " ".join(n.attrib.values()).split()), None)
    if toc is None:
        toc = navs[0] if navs else None
    if toc is None:
        return []
    return [(*_split_href(a.get("href"), start, resolve), _text(a))
            for a in toc.iter("a")
            if a.get("href") and _text(a) and sum(1 for _ in a.iterancestors("li")) <= depth]


def _read_ncx(raw: bytes, start: str, resolve, depth: int) -> list[tuple[str, str, str]]:
    out = []
    for point in _parse_xml(raw).iterfind(".//{*}navPoint"):
        label, content = point.find("{*}navLabel/{*}text"), point.find("{*}content")
        if (label is not None and label.text and content is not None and content.get("src")
                and sum(1 for _ in point.iterancestors("{*}navPoint")) < depth):
            out.append((*_split_href(content.get("src"), start, resolve),
                        " ".join(label.text.split())))
    return out


def _mark_chapters(root: etree._Element, entries: list[tuple[str, str]], demote: bool) -> None:
    """Put an <h1> where the table of contents says each chapter starts.

    The book's own headings are demoted, so sections do not become chapters,
    and a heading that only repeats the chapter's title is removed, so it is
    not read twice.
    """
    body = root.find(".//body")
    if body is None:
        return
    if demote:
        for el in body.iter(*_HEADINGS):
            el.tag = f"h{min(6, int(el.tag[1]) + 2)}"
    by_id = {el.get("id") or el.get("name"): el for el in body.iter(etree.Element)
             if el.get("id") or el.get("name")}
    placed = set()
    for frag, label in entries:
        target = by_id.get(frag) if frag else None
        # An anchor sits inside its paragraph or heading; the title goes before that.
        while (target is not None and target.tag not in _BLOCKS and target is not body
               and target.getparent() is not body):
            target = target.getparent()
        if target is body:
            target = None
        if target in placed:
            continue
        placed.add(target)
        heading = etree.Element("h1")
        heading.text = label
        if target is None:
            heading.tail, body.text = body.text, None
            body.insert(0, heading)
        else:
            target.addprevious(heading)
        _drop_repeated_title(body, heading, label)


def _drop_repeated_title(body: etree._Element, heading: etree._Element, label: str) -> None:
    def key(text: str) -> str:
        return re.sub(r"\W+", "", text).lower()

    seen, doomed = False, []
    for el in body.iter(etree.Element):
        if el is heading:
            seen = True
        elif seen and el.tag in _HEADINGS:
            if el.tag == "h1" or key(_text(el)) not in key(label):
                break
            doomed.append(el)
        elif seen and el.tag == "p" and _text(el):
            if key(_text(el)) != key(label):
                break
            doomed.append(el)  # A title set as a bold paragraph.
    for el in doomed:
        _drop(el)


# --- PDF ------------------------------------------------------------------------

def _from_pdf(path: Path) -> Book:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise EbookError("this PDF is password-protected")
    pages = [[line.strip() for line in (page.extract_text() or "").splitlines()]
             for page in reader.pages]
    if sum(len("".join(p)) for p in pages) < 40 * max(1, len(pages)):
        raise EbookError("almost no text in this PDF: it is probably scanned. "
                         "Run OCR first (ocrmypdf in.pdf out.pdf)")

    # Running headers and footers: the same edge line (ignoring its page
    # number) on many pages.
    def shape(line: str) -> str:
        return (re.sub(r"\d+", "", line) if len(line) < 80 else line).strip().lower()

    edges = Counter(shape(line) for p in pages for line in {*p[:2], *p[-2:]} if line)
    limit = max(4, len(pages) // 10)

    def keep(page: list[str], i: int) -> bool:
        if 2 <= i < len(page) - 2:
            return True
        if re.fullmatch(r"\W*(\d+|[ivxlc]+)\W*", page[i], re.IGNORECASE):
            return False
        seen = edges[shape(page[i])]
        # A line that ends a sentence is the book's own, unless nearly every page has it.
        return not (seen >= limit and len(page[i]) < 80
                    and (seen >= 0.8 * len(pages) or not re.search(r"[.!?][\"'”’)\]]*$", page[i])))

    marks: dict[int, list[str]] = {}

    def walk(outline, depth: int = 0) -> None:
        for item in outline:
            if isinstance(item, list):
                walk(item, depth + 1)
            elif depth == 0:
                page = reader.get_destination_page_number(item)
                if page is not None and page >= 0:
                    marks.setdefault(page, []).append(" ".join(str(item.title).split()))

    walk(reader.outline)

    lines: list[str] = []
    for number, page in enumerate(pages):
        page = [line for i, line in enumerate(page) if keep(page, i)]
        for title in marks.get(number, []):
            _place(page, title)
        lines += page
    text = _reflow(lines)
    text = re.sub(r"(?<=[.!?,;:\"'”’])\s?\[\d{1,3}\](?=\s|$)", "", text)  # Footnote numbers.
    info = reader.metadata
    return Book(text if marks else text_to_markdown(text),
                (info.title if info else None) or None, (info.author if info else None) or None)


_ENDS = r"[.!?。！？][\"'”’)\]」』]*"
_CJK = r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]"


def _place(page: list[str], title: str) -> None:
    """Put a bookmark's chapter heading where the page starts it, and take out the printed
    title, so that it is not read twice. A chapter need not start at the top of its page."""
    def key(text: str) -> str:
        return re.sub(r"\W+", "", text).lower()

    for i in range(len(page)):
        for span in (1, 2, 3):  # A long title runs over several lines.
            if key(" ".join(page[i:i + span])) == key(title) and key(title):
                page[i:i + span] = ["", f"# {title}", ""]
                return
    at = next((i for i, line in enumerate(page) if _CHAPTER_LINE.match(line)), 0)
    page[at:at] = ["", f"# {title}", ""]


def _reflow(lines: list[str]) -> str:
    """Join lines broken by the page width; a short line ending a sentence ends a paragraph."""
    lengths = sorted(len(line) for line in lines if len(line) > 20)
    full = lengths[len(lengths) * 3 // 4] if lengths else 60
    out, current = [], ""

    def flush() -> None:
        nonlocal current
        if current:
            out.append(current)
        current = ""

    for line in lines:
        if line.startswith("# ") or (_CHAPTER_LINE.match(line) and not current.endswith((",", "-"))):
            flush()
            out.append(line)
        elif line:
            if current.endswith("-") and current[-2:-1].islower() and line[0].islower():
                current = current[:-1] + line
            elif current.endswith("\u00ad") or (re.search(_CJK + "$", current) and re.match(_CJK, line)):
                current += line
            else:
                current = f"{current} {line}".strip()
            if len(line) < full * 0.75 and re.search(_ENDS + r"$", line):
                flush()
        # Blank lines are ignored mid-sentence: they are usually page breaks.
        elif re.search(_ENDS + r"$|:$", current):
            flush()
    flush()
    return "\n\n".join(out)
