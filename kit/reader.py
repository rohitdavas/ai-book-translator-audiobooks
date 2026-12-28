"""The file behind the reader (website/reader): both languages, sentence by
sentence, and when each sentence is heard. The two scripts each add their half.

    {"reader": 1, "title", "author", "to": "en", "audio": "book-en.m4b" or null,
     "chapters": [{"title", "blocks": [{"k": "paragraph", "s": [[original, text, seconds], ...]}]}]}

An empty original belongs to the sentence before it. Seconds are left out of what is not read aloud.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_left
from collections.abc import Sequence
from difflib import SequenceMatcher
from itertools import accumulate
from pathlib import Path

from .narrate import Document
from .narrate.document import Block, parse_markdown
from .narrate.timing import displayed_starts, sentences

ENDING = ".reader.json"


def beside(book: Path) -> Path:
    return book.with_name(book.stem + ENDING)


# How many sentences of one language make how many of the other, and how unusual that is.
_MOVES = {(1, 1): 0, (2, 1): 2.3, (1, 2): 2.3, (2, 2): 4.4, (3, 1): 4.5, (1, 3): 4.5, (1, 0): 6, (0, 1): 6}


def _align(a: Sequence[str], b: Sequence[str]) -> list[tuple[int, int]]:
    """Which run of ``a`` goes with which of ``b``, by length (Gale and Church, 1993)."""
    if len(a) == len(b):
        return [(1, 1)] * len(a)
    scale = sum(map(len, b)) / max(1, sum(map(len, a)))
    la, lb = [len(x) * scale for x in a], [len(x) for x in b]
    best: dict[tuple[int, int], tuple[float, tuple[int, int] | None]] = {(0, 0): (0.0, None)}
    for i in range(len(a) + 1):
        for j in range(len(b) + 1):
            for (m, n), unusual in _MOVES.items():
                before = best.get((i - m, j - n))
                if before is None:
                    continue
                x, y = sum(la[i - m:i]), sum(lb[j - n:j])
                cost = before[0] + unusual + (x - y) ** 2 / (7 * (x + y) + 1)
                if (i, j) not in best or cost < best[i, j][0]:
                    best[i, j] = (cost, (m, n))
    moves, at = [], (len(a), len(b))
    while at != (0, 0):
        move = best[at][1]
        moves.append(move)
        at = (at[0] - move[0], at[1] - move[1])
    return moves[::-1]


def pair(original: str, text: str) -> list[list]:
    """[original, text] for each sentence of ``text``."""
    a, b = sentences(original), sentences(text)
    if not b:
        return [[original, ""]] if a else []
    if len(a) * len(b) > 40_000:
        return [[original if n == 0 else "", s] for n, s in enumerate(b)]
    pairs: list[list] = []
    i = j = 0
    early = ""  # Sentences left out before the first one that was not.
    for m, n in _align(a, b):
        source = "".join(a[i:i + m])
        for number, sentence in enumerate(b[j:j + n]):
            pairs.append([(early + source) if number == 0 else "", sentence])
            early = ""
        if not n:
            if pairs:
                pairs[-1][0] += source
            else:
                early += source
        i, j = i + m, j + n
    return pairs


def _chapters(blocks: list[tuple[Block, str]]) -> list[dict]:
    chapters: list[dict] = []
    for block, original in blocks:
        starts = block.is_heading() and block.level <= 2
        if starts or not chapters:
            chapters.append({"title": block.text if starts else "", "blocks": []})
        chapters[-1]["blocks"].append({"k": block.kind.value, "s": pair(original, block.text)})
    return chapters


def _blocks(markdown: str) -> list[Block]:
    return parse_markdown(markdown, skip_code=False)


def _match(a: Sequence[Block], b: Sequence[Block], reach: int = 80) -> list[tuple[int, int]]:
    """Like ``_align``, for the paragraphs of two whole books. Only pairs about equally far
    into both are looked at, or it would take too long; a heading likes a heading."""
    into = [list(accumulate((len(x.text) for x in blocks), initial=0)) for blocks in (a, b)]
    scale = into[1][-1] / max(1, into[0][-1])
    best: list[dict[int, tuple[float, tuple[int, int] | None]]] = [{} for _ in range(len(a) + 1)]
    best[0][0] = (0.0, None)
    for i in range(len(a) + 1):
        middle = bisect_left(into[1], into[0][i] * scale)
        last = len(b) if i == len(a) else min(len(b), middle + reach)
        for j in range(max(0, middle - reach), last + 1):
            for (m, n), unusual in _MOVES.items():
                before = best[i - m].get(j - n) if i >= m and j >= n else None
                if before is None:
                    continue
                x, y = (into[0][i] - into[0][i - m]) * scale, into[1][j] - into[1][j - n]
                odd = any(k.is_heading() for k in a[i - m:i]) != any(k.is_heading() for k in b[j - n:j])
                cost = before[0] + unusual + 3 * odd + (x - y) ** 2 / (7 * (x + y) + 1)
                if j not in best[i] or cost < best[i][j][0]:
                    best[i][j] = (cost, (m, n))
    moves, i, j = [], len(a), len(b)
    while i or j:
        m, n = best[i][j][1]
        moves.append((m, n))
        i, j = i - m, j - n
    return moves[::-1]


def _beside(before: Sequence[Block], after: Sequence[Block], moves: list[tuple[int, int]]) -> list[tuple[Block, str]]:
    """Each block of ``after`` with its original."""
    matched: list[tuple[Block, str]] = []
    i = j = 0
    early = ""  # Originals left out before the first that was not.
    for m, n in moves:
        source = " ".join(b.text for b in before[i:i + m])
        if n:
            matched += [(b, f"{early} {source}".strip() if k == 0 else "") for k, b in enumerate(after[j:j + n])]
            early = ""
        elif matched:
            last, original = matched[-1]
            matched[-1] = (last, f"{original} {source}".strip())
        else:
            early = f"{early} {source}".strip()
        i, j = i + m, j + n
    return matched


def from_two_books(original: str, translation: str) -> list[dict]:
    """Chapters with both languages, from two books somebody has, as Markdown."""
    before, after = _blocks(original), _blocks(translation)
    if not before or not after:
        return []
    return _chapters(_beside(before, after, _match(before, after)))


def timed(chapters: list[dict], old: dict) -> bool:
    """Put the times of ``old`` on ``chapters``, if the words are the same."""
    if _texts({"chapters": chapters}) != _texts(old):
        return False
    pairs = zip((b for c in chapters for b in c["blocks"]), (b for c in old["chapters"] for b in c["blocks"]))
    for new, had in pairs:
        if len(new["s"]) == len(had["s"]):
            for sentence, (_, _, *at) in zip(new["s"], had["s"]):
                sentence += at
    return True


def from_translation(passages: list[list[str]], results: list[str]) -> list[dict]:
    """Chapters with both languages, from what was sent to the model and what came back."""
    matched: list[tuple[Block, str]] = []
    for passage, result in zip(passages, results, strict=True):
        before, after = _blocks("\n\n".join(passage)), _blocks(result)
        if len(before) == len(after):
            matched += [(b, a.text) for a, b in zip(before, after)]
            continue
        # Paragraphs were merged or split.
        moves = _align([b.text for b in before], [b.text for b in after])
        joined = _beside(before, after, moves)
        if matched and moves and not moves[0][1]:  # Left out at the start of this passage.
            last, original = matched[-1]
            lost = " ".join(b.text for b in before[:moves[0][0]])
            matched[-1] = (last, f"{original} {lost}".strip())
            joined = _beside(before[moves[0][0]:], after, moves[1:])
        matched += joined
    return _chapters(matched)


def _texts(book: dict) -> list[str]:
    return ["".join(s[1] for s in block["s"]) for c in book["chapters"] for block in c["blocks"]]


def load(path: Path) -> dict | None:
    try:
        book = json.loads(path.read_text(encoding="utf-8"))
        _texts(book)
        return book if book.get("reader") == 1 else None
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None


def save(path: Path, chapters: list[dict], title: str, author: str | None, to: str,
         audio: str | None = None) -> Path:
    book = {"reader": 1, "title": title, "author": author or "", "to": to, "audio": audio, "chapters": chapters}
    old = load(path)
    if not audio and old and old.get("audio") and _texts(old) == _texts(book):
        return path  # Translated again with the same words: the times still hold.
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(book, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return part.replace(path)


def with_sound(whole: Document, spoken: Sequence, translated: dict | None) -> list[dict]:
    """Chapters of the book as it was read aloud. ``spoken`` is ``RenderResult.spoken``;
    the originals come from the file the translation left, matched by their words,
    as the book may have been corrected since."""
    blocks = [block for chapter in whole for block in chapter.blocks]
    originals = [""] * len(blocks)
    if translated:
        key = lambda text: re.sub(r"[\W_]+", "", text).lower()  # noqa: E731
        known = [("".join(s[1] for s in b["s"]), "".join(s[0] for s in b["s"]))
                 for c in translated["chapters"] for b in c["blocks"]]
        matcher = SequenceMatcher(None, [key(t) for t, _ in known], [key(b.text) for b in blocks], autojunk=False)
        for kind, a, a_end, b, b_end in matcher.get_opcodes():
            if kind == "equal" or kind == "replace" and a_end - a == b_end - b:
                originals[b:b_end] = [original for _, original in known[a:a_end]]
    chapters = _chapters(list(zip(blocks, originals)))
    # What was read is the book with parts left out, in the same order.
    waiting = iter(spoken)
    now = next(waiting, None)
    for block, made in zip(blocks, (b for c in chapters for b in c["blocks"]), strict=True):
        if now and now[0] is block:
            starts = displayed_starts([s[1] for s in made["s"]], now[1])
            for sentence, start in zip(made["s"], starts):
                sentence.append(round(start, 2))
            now = next(waiting, None)
    return chapters
