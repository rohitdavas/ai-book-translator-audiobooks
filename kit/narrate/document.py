"""Markdown to a structure worth narrating.

This is a deliberately small block-level parser rather than a CommonMark
implementation. Narration only cares about a handful of shapes -- headings,
paragraphs, lists, tables, quotes -- and needs each one turned into ordinary
sentences. A focused parser keeps that behaviour predictable and testable.

Supported: ATX headings, YAML front matter, fenced and indented code, pipe
tables, ordered and unordered lists (including nesting), block quotes,
horizontal rules, and inline emphasis, code, links, images and footnotes.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class BlockKind(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE_ROW = "table_row"
    QUOTE = "quote"
    CODE = "code"


@dataclass(frozen=True)
class Block:
    """One narratable unit of text."""

    kind: BlockKind
    text: str
    level: int = 0
    """Heading depth, or list nesting depth."""

    def is_heading(self) -> bool:
        return self.kind is BlockKind.HEADING


@dataclass
class Chapter:
    """A run of blocks that will become one chapter of the output."""

    title: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return sum(len(b.text.split()) for b in self.blocks)

    def is_empty(self) -> bool:
        return not any(b.text.strip() for b in self.blocks)


@dataclass
class Document:
    """A parsed Markdown document, split into chapters."""

    chapters: list[Chapter] = field(default_factory=list)
    title: str | None = None
    everything: list[Chapter] = field(default_factory=list)
    """Also the chapters that are not read aloud, where some were left out."""

    @property
    def word_count(self) -> int:
        return sum(c.word_count for c in self.chapters)

    def __iter__(self) -> Iterator[Chapter]:
        return iter(self.chapters)

    def __len__(self) -> int:
        return len(self.chapters)


# --- inline handling ---------------------------------------------------------

_INLINE_RULES: list[tuple[re.Pattern[str], str]] = [
    # images: keep alt text, drop the target
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),
    # links: keep the label
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),
    (re.compile(r"\[([^\]]+)\]\[[^\]]*\]"), r"\1"),
    # bare autolinks
    (re.compile(r"<(https?://[^>]+)>"), r"\1"),
    # footnote references, also as bare numbers: "[1]", or raised figures after a stop
    (re.compile(r"\[\^[^\]]+\]"), ""),
    (re.compile(r"(?<=[\w.,;:!?\"'”’)])\[\d{1,3}\]"), ""),
    (re.compile(r"(?<=[.,;:!?\"”’)])[⁰¹²³⁴-⁹]+"), ""),
    # inline code
    (re.compile(r"`{1,3}([^`]+)`{1,3}"), r"\1"),
    # bold / italic / strikethrough
    (re.compile(r"\*\*\*([^*]+)\*\*\*"), r"\1"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"(?<!\w)\*([^*\n]+)\*(?!\w)"), r"\1"),
    (re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)"), r"\1"),
    (re.compile(r"~~([^~]+)~~"), r"\1"),
    # stray html tags
    (re.compile(r"</?[a-zA-Z][^>]*>"), ""),
]


def strip_inline(text: str) -> str:
    """Remove inline Markdown syntax, keeping the words."""
    for pattern, replacement in _INLINE_RULES:
        text = pattern.sub(replacement, text)
    return text.strip()


# --- block parsing -----------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_HRULE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _looks_like_table_row(line: str) -> bool:
    return line.count("|") >= 2 and line.strip().startswith(("|", " "))


def _split_row(line: str) -> list[str]:
    cells = line.strip().strip("|").split("|")
    return [strip_inline(c.strip()) for c in cells]


def _table_sentences(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    """Render a pipe table as sentences.

    A table read column-by-column is unintelligible. Each row becomes one
    sentence that pairs the first cell with the remaining headers, which is
    how a person would read it aloud.
    """
    sentences: list[str] = []
    for row in rows:
        if not any(cell.strip() for cell in row):
            continue
        subject = row[0].strip() if row else ""
        pairs = []
        for head, cell in zip(header[1:], row[1:], strict=False):
            cell = cell.strip()
            if not cell or cell in {"-", "--", "n/a", "N/A"}:
                continue
            pairs.append(f"{head.strip()}: {cell}" if head.strip() else cell)
        if subject and pairs:
            sentences.append(f"{subject}. " + ". ".join(pairs) + ".")
        elif subject:
            sentences.append(f"{subject}.")
        elif pairs:
            sentences.append(". ".join(pairs) + ".")
    return sentences


def parse_markdown(source: str, *, skip_code: bool = True) -> list[Block]:
    """Parse Markdown into a flat list of narratable blocks."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[Block] = []
    paragraph: list[str] = []
    quote: list[str] = []
    table: list[list[str]] = []
    index = 0

    def flush_paragraph() -> None:
        if paragraph:
            text = strip_inline(" ".join(paragraph).strip())
            if text:
                blocks.append(Block(BlockKind.PARAGRAPH, text))
            paragraph.clear()

    def flush_quote() -> None:
        if quote:
            text = strip_inline(" ".join(quote).strip())
            if text:
                blocks.append(Block(BlockKind.QUOTE, text))
            quote.clear()

    def flush_table() -> None:
        if table:
            header, *rows = table
            for sentence in _table_sentences(header, rows):
                blocks.append(Block(BlockKind.TABLE_ROW, sentence))
            table.clear()

    def flush_all() -> None:
        flush_paragraph()
        flush_quote()
        flush_table()

    # YAML front matter
    if lines and lines[0].strip() == "---":
        for end, line in enumerate(lines[1:], start=1):
            if line.strip() in {"---", "..."}:
                index = end + 1
                break

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        # fenced code
        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(1)
            flush_all()
            index += 1
            body: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith(marker):
                body.append(lines[index])
                index += 1
            index += 1
            if not skip_code and body:
                blocks.append(Block(BlockKind.CODE, "\n".join(body)))
            continue

        if not stripped:
            flush_all()
            index += 1
            continue

        if _HRULE.match(line):
            flush_all()
            index += 1
            continue

        # a footnote's own text, with the lines that carry it on
        if re.match(r"\[\^[^\]]+\]:", stripped):
            flush_all()
            index += 1
            while index < len(lines) and lines[index].startswith(("    ", "\t")) and lines[index].strip():
                index += 1
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_all()
            text = strip_inline(heading.group(2))
            if text:
                blocks.append(Block(BlockKind.HEADING, text, level=len(heading.group(1))))
            index += 1
            continue

        quoted = _QUOTE.match(line)
        if quoted:
            flush_paragraph()
            flush_table()
            quote.append(quoted.group(1))
            index += 1
            continue
        flush_quote()

        # table: a header row followed by a separator row
        if (
            _looks_like_table_row(line)
            and index + 1 < len(lines)
            and _TABLE_SEP.match(lines[index + 1])
        ):
            flush_paragraph()
            flush_table()
            table.append(_split_row(line))
            index += 2
            while index < len(lines) and _looks_like_table_row(lines[index]):
                table.append(_split_row(lines[index]))
                index += 1
            flush_table()
            continue

        bullet = _BULLET.match(line)
        ordered = _ORDERED.match(line)
        if bullet or ordered:
            flush_paragraph()
            flush_table()
            match = bullet or ordered
            assert match is not None
            indent = len(match.group(1).replace("\t", "    "))
            content = match.group(2) if bullet else match.group(3)
            # absorb continuation lines that belong to this item
            index += 1
            while index < len(lines):
                nxt = lines[index]
                if not nxt.strip():
                    break
                if _BULLET.match(nxt) or _ORDERED.match(nxt) or _HEADING.match(nxt):
                    break
                if len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                content += " " + nxt.strip()
                index += 1
            text = strip_inline(content)
            if text:
                blocks.append(Block(BlockKind.LIST_ITEM, text, level=indent // 2))
            continue

        paragraph.append(stripped)
        index += 1

    flush_all()
    return blocks


def build_document(
    source: str,
    *,
    chapter_levels: Sequence[int] = (1, 2),
    skip_code: bool = True,
    fallback_title: str = "Chapter",
) -> Document:
    """Parse Markdown and group the blocks into chapters."""
    blocks = parse_markdown(source, skip_code=skip_code)
    levels = set(chapter_levels)

    document = Document()
    current: Chapter | None = None

    for block in blocks:
        if block.is_heading() and block.level in levels:
            if current is not None and not current.is_empty():
                document.chapters.append(current)
            if document.title is None and block.level == min(levels, default=1):
                document.title = block.text
            current = Chapter(title=block.text, blocks=[block])
            continue
        if current is None:
            current = Chapter(title=fallback_title)
        current.blocks.append(block)

    if current is not None and not current.is_empty():
        document.chapters.append(current)

    # A document whose first chapter is only its own title adds nothing.
    document.chapters = [c for c in document.chapters if not c.is_empty()]
    return document


def load_document(path: str | Path, **kwargs: object) -> Document:
    """Read a Markdown file and parse it."""
    text = Path(path).read_text(encoding="utf-8")
    document = build_document(text, **kwargs)  # type: ignore[arg-type]
    if document.title is None:
        document.title = Path(path).stem.replace("-", " ").replace("_", " ").title()
    return document
