#!/usr/bin/env python3
"""Translate an ebook. Any common format in, an English EPUB out, on this machine.

    python3 translate.py                       # opens a page to choose the book
    python3 translate.py book.epub             # -> book-en.epub
    python3 translate.py book.epub --sample    # only the first page or so, to judge it

The book's language is detected; 102 are supported (--languages lists them).
Interrupted? Run the same command again: it carries on from where it stopped.
"""

from __future__ import annotations

from kit.start import check_writable, keep_awake, one_at_a_time, stop_cleanly, use_project_python

if __name__ == "__main__":
    use_project_python()

import argparse
import json
import sys
from pathlib import Path

from kit import ebook, eta
from kit.languages import LANGUAGES, find
from kit.steps import doubts, plan_translation, save_translation
from kit.translation import MODELS, TranslateError, check_choice, chosen, explain, translate_all

FORMATS = (".epub", ".docx", ".md")


def main() -> int:
    if len(sys.argv) == 1:
        from kit.web import serve
        return serve("translate")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("book", type=Path, nargs="?", help=" ".join(ebook.SUPPORTED))
    parser.add_argument("--to", default="English", metavar="LANGUAGE", help="default: English")
    parser.add_argument("-o", "--output", type=Path,
                        help=f"default: <book>-en.epub; can also end in {' or '.join(FORMATS[1:])}")
    parser.add_argument("--sample", action="store_true", help="translate only the first page or so")
    parser.add_argument("--title", help="the translated title (default: the model translates it)")
    parser.add_argument("--author", help="default: as written in the book")
    parser.add_argument("--names", type=Path, help='fixed translations: {"Józio": "Jozio"}')
    parser.add_argument("--model", choices=MODELS,
                        help="heavier reads better (default: the heaviest already downloaded)")
    parser.add_argument("--toc-depth", type=int, default=2, help="EPUB contents levels to keep (default 2)")
    parser.add_argument("--languages", action="store_true", help="list the languages and stop")
    args = parser.parse_args()
    if args.languages:
        print("\n".join(LANGUAGES))
        return 0
    if not args.book:
        parser.error("name a book, or give no options at all to open the page")
    if not args.book.is_file():
        parser.error(f"no such file: {args.book}")
    to = find(args.to)
    code = LANGUAGES[to]
    output = args.output or args.book.with_name(
        f"{args.book.stem}-{code}" + ("-sample.md" if args.sample else ".epub"))
    if output.suffix.lower() not in FORMATS:
        parser.error(f"the output must end in one of: {' '.join(FORMATS)}")
    if output.resolve() == args.book.resolve():
        parser.error("the output would replace the book")

    book = ebook.load(args.book, args.toc_depth)
    model = args.model or chosen()
    if not model:
        raise TranslateError(f"choose a translation model\n{explain()}")
    check_choice(model)
    names = json.loads(args.names.read_text(encoding="utf-8")) if args.names else {}
    plan = plan_translation(book, to, args.sample, args.title)
    check_writable(output)
    one_at_a_time()
    keep_awake()
    results = translate_all(plan.jobs, names, to, model)

    title, beside = save_translation(output, plan, results, to, args.title or args.book.stem.replace("_", " "),
                                     args.author)
    print(f"to read both side by side: {beside}")
    checks = doubts(results)
    for line in checks:
        print(f"CHECK: {line}")
    words = sum(len(text.split()) for text, _ in results)
    print(f"\n{output}  \"{title}\", {words:,} words, {len(checks)} passages to check")
    if args.sample and (seconds := eta.estimate(f"translate:{model}", plan.whole)):
        print(f"The whole book would take {eta.words(seconds)} on this computer.")
    return 0


if __name__ == "__main__":
    stop_cleanly()
    try:
        sys.exit(main())
    except (ebook.EbookError, TranslateError, ValueError, OSError) as exc:
        sys.exit(f"error: {exc}")
    except KeyboardInterrupt:
        sys.exit("\nstopped; run the same command again to continue")
