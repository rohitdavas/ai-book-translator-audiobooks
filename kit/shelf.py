"""The books folder: one folder for each book, holding the book and all that is made of it.

Every file made of ``Name`` begins with ``Name``, so a file's name alone says where it
belongs. Only the standard library and ``languages`` are used: the page runs this too.
"""

from __future__ import annotations

from pathlib import Path

from .languages import LANGUAGES

_CODES = set(LANGUAGES.values())
_READER = ".reader.json"


def folder_of(name: str) -> str:
    """The name of the book a file belongs to."""
    stem = name[:-len(_READER)] if name.endswith(_READER) else Path(name).stem
    stem = stem.removesuffix("-sample")
    base, dash, code = stem.rpartition("-")
    if not dash or not base:
        return stem
    if code in _CODES:
        return base
    head, dash, first = base.rpartition("-")  # A code of two pieces, such as zh-Hant.
    if dash and head and f"{first}-{code}" in _CODES:
        return head
    return stem


def find(books: Path, name: str) -> Path | None:
    """The file of this name in a book's folder, or loose in ``books``. Nothing outside it."""
    if not name or Path(name).name != name or "\\" in name or name.startswith("."):
        return None
    usual = books / folder_of(name) / name
    others = (folder / name for folder in books.glob("*") if folder.is_dir())
    return next((p for p in (usual, books / name, *others) if p.is_file()), None)


def files(books: Path) -> list[Path]:
    """Every book's files, and any still loose."""
    found = [*books.glob("*"), *books.glob("*/*")]
    return [f for f in found if f.is_file() and not f.name.startswith(".")
            and not f.parent.name.startswith(".") and f.suffix != ".part"]


def tidy(books: Path) -> None:
    """Move loose files into their book's folder. Nothing is ever replaced."""
    for file in [f for f in books.glob("*") if f.is_file() and not f.name.startswith(".") and f.suffix != ".part"]:
        target = books / folder_of(file.name) / file.name
        if target.exists() or (target.parent.exists() and not target.parent.is_dir()):
            continue
        target.parent.mkdir(exist_ok=True)
        file.rename(target)
