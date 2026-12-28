"""What the two scripts and the web page have in common around the models: turning a book into
passages, putting the answers together again, and describing a book."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import ebook, epub, reader
from .languages import LANGUAGES, is_english
from .narrate.document import Document
from .narration import WORDS_PER_MINUTE, chapters_of
from .translation import passages, size


@dataclass
class Plan:
    """A book cut up for the translation model. ``jobs`` are (passage, the text before it),
    with the title first if that is to be translated too."""

    book: ebook.Book
    groups: list[list[str]]
    jobs: list[tuple[list[str], str]]
    title_too: bool
    whole: int = 0  # Bytes of all the book's passages, also when only a sample is cut.


def english_name(stem: str, sample: bool = False) -> str:
    """``stem`` saying that what is in the file is English: ``book-en``, ``book-en-sample``."""
    base = stem.removesuffix("-sample")
    tail = "-sample" if sample or base != stem else ""
    return base.removesuffix("-en") + "-en" + tail


def sound_name(book: Path, sample: bool) -> str:
    """The audiobook's name without its ending. It says the language read: English, today."""
    return english_name(book.stem, sample)


def letters(document: Document) -> int:
    """How much text is read aloud: what the time that takes goes by."""
    return sum(len(block.text) for chapter in document for block in chapter.blocks)


def plan_translation(book: ebook.Book, to: str, sample: bool = False, title: str | None = None) -> Plan:
    body = re.sub(r"\A---\n.*?\n(?:---|\.\.\.)\n", "", book.markdown, flags=re.DOTALL)
    if to == "English" and is_english(body):
        raise ebook.EbookError("this book is already in English; make the audiobook with audiobook.py")
    groups = passages(body)
    whole = sum(size("".join(g)) for g in groups)
    if sample:
        long = next((n for n, g in enumerate(groups, 1) if size("".join(g)) > 600), 1)
        groups = groups[:long + 1]
    if not groups:
        raise ebook.EbookError("no readable text found")
    title_too = bool(book.title) and not title
    jobs, before = ([([book.title], "")] if title_too else []), ""
    for group in groups:
        heading = group[0].startswith("#")
        jobs.append((group, "" if heading else before))
        # At most 900 bytes, so that no script can overfill the model's memory.
        before = "" if heading else group[-1][-600:].encode()[-900:].decode(errors="ignore")
    return Plan(book, groups, jobs, title_too, whole)


def _write_docx(output: Path, text: str) -> None:
    import pypandoc

    done = subprocess.run([pypandoc.get_pandoc_path(), "-f", "markdown", "-o", str(output)],
                          input=text.encode(), capture_output=True)
    if done.returncode:
        raise ebook.EbookError(done.stderr.decode(errors="replace").strip()[-300:])


def save_translation(output: Path, plan: Plan, results: list[list[str]], to: str, title: str,
                     author: str | None) -> tuple[str, Path]:
    """Write the book, and beside it the file for the reader. ``title`` is for a book
    whose own was not translated. Returns the title used and the reader's file."""
    if plan.title_too:
        title = " ".join(results[0][0].split())
        results = results[1:]
    author = author or plan.book.author
    text = "\n\n".join(result for result, _ in results)
    part = output.with_name(f"{output.stem}.part{output.suffix}")  # Whole files only.
    if output.suffix.lower() == ".epub":
        epub.write(part, text, title, author, LANGUAGES[to], plan.book.cover)
    else:
        front = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n"
                        for k, v in (("title", title), ("author", author)) if v)
        text = f"---\n{front}---\n\n{text}\n"
        if output.suffix.lower() == ".docx":
            _write_docx(part, text)
        else:
            part.write_text(text, encoding="utf-8")
    part.replace(output)
    chapters = reader.from_translation(plan.groups, [result for result, _ in results])
    return title, reader.save(reader.beside(output), chapters, title, author, LANGUAGES[to])


def read_as_is(path: Path, title: str | None = None, author: str | None = None) -> Path:
    """The reader's file for a book already in English: its own text, no original beside it.
    One that has originals or a voice already is left as it is, for they took work to make."""
    book = ebook.load(path)
    if is_english(book.markdown) is False:
        raise ebook.EbookError("this book is not in English; translate it first")
    beside = reader.beside(path.with_name(english_name(path.stem) + path.suffix))
    for there in (beside, reader.beside(path)):
        old = reader.load(there)
        if old and (old.get("audio") or any(s[0] for c in old["chapters"] for b in c["blocks"] for s in b["s"])):
            return there
    title = title or book.title or path.stem.replace("_", " ")
    document, _ = chapters_of(book, title)
    if not document.chapters:
        raise ebook.EbookError("No readable text was found in this book")
    chapters = reader.with_sound(Document(document.everything), [], None)
    return reader.save(beside, chapters, title, author or book.author, "en")


def read_pair(first: Path, second: Path) -> Path:
    """The reader's file for a book somebody has in two languages: ``first`` the original and
    ``second`` the translation, or the other way round if only ``first`` is in English."""
    books = [ebook.load(first), ebook.load(second)]
    if books[0].markdown == books[1].markdown:
        raise ebook.EbookError("These two are the same text")
    english = [is_english(book.markdown) for book in books]
    if english[0] and not english[1]:
        first, second, books, english = second, first, books[::-1], english[::-1]
    chapters = reader.from_two_books(books[0].markdown, books[1].markdown)
    if not chapters:
        raise ebook.EbookError("No readable text was found in this book")
    beside = reader.beside(second)
    old = reader.load(beside)
    audio = old["audio"] if old and old.get("audio") and reader.timed(chapters, old) else None
    title = books[1].title or second.stem.replace("_", " ")
    return reader.save(beside, chapters, title, books[1].author or books[0].author,
                       "en" if english[1] else "", audio)


def doubts(results: list[list[str]]) -> list[str]:
    """Passages worth a look, as the page and the terminal show them."""
    return [f"{wrong}: {' '.join(text.split())[:90]}" for text, wrong in results if wrong]


def names_from(text: str) -> dict[str, str]:
    """Names to spell one's own way, typed one per line: Józio = Jozio."""
    return dict(re.split(r"\s*=\s*", line.strip(), maxsplit=1)
                for line in text.splitlines() if re.search(r"\S\s*=\s*\S", line))


def safe_name(name: str) -> str:
    """A file name that every system takes, for a book of a kind that can be read."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", Path(name.replace("\\", "/")).name).lstrip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name.split(".")[0].rstrip()):
        name = f"_{name}"  # Names that Windows keeps for itself.
    while len(name.encode()) > 150:  # Room for what gets added; most systems stop at 255.
        name = Path(name).stem[:-1].rstrip() + Path(name).suffix
    if Path(name).suffix.lower() not in ebook.SUPPORTED:
        raise ebook.EbookError("This kind of file cannot be read. Use EPUB, Kindle, PDF, Word or text")
    return name


def details(path: Path) -> dict:
    """What the page shows about a book."""
    book = ebook.load(path)
    title = book.title or path.stem.replace("_", " ")
    document, skipped = chapters_of(book, title)
    if not document.chapters:
        raise ebook.EbookError("No readable text was found in this book")
    return {"book": path.name, "title": title, "author": book.author or "",
            "english": is_english(book.markdown), "size": size(book.markdown), "skipped": skipped,
            "minutes": document.word_count / WORDS_PER_MINUTE, "letters": letters(document),
            "chapters": [[c.title, c.word_count] for c in document]}
