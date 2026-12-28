# Extending the kit

For people, and for the AI agents working with them. Each recipe says what to change,
how to check it, and what usually goes wrong. The recipes marked ✔ were followed exactly
as written, to make sure they work.

- [Start here](#start-here)
- [Working with an AI agent](#working-with-an-ai-agent)
- [How a book moves through the code](#how-a-book-moves-through-the-code)
- Recipes: [a new book format](#read-a-new-book-format) ·
  [words said wrongly](#fix-words-that-are-said-wrongly) ·
  [chapters to skip](#skip-other-chapters) ·
  [another translation model](#use-another-translation-model) ·
  [a stricter check](#catch-another-kind-of-bad-translation) ·
  [another voice engine](#use-another-voice-engine) ·
  [audiobooks in another language](#audiobooks-in-another-language) ·
  [a new option](#add-an-option)
- [Before you share it](#before-you-share-it)

## Start here

```bash
./setup.sh
.venv/bin/python -m kit.tests     # seconds; loads no models
```

(On Windows: `setup.bat`, then `.venv\Scripts\python -m kit.tests`.)

You can check most changes without waiting for a model:

```bash
.venv/bin/python audiobook.py book.epub --list       # the chapters it found
.venv/bin/python audiobook.py book.epub --preview    # every word as it will be spoken
```

## Working with an AI agent

Open this folder in your coding agent and say what you want in plain words. The project
is prepared for it:

- [AGENTS.md](../AGENTS.md) tells the agent how to make a book, how the code is laid out,
  and which mistakes have already been made. Many agents read it by themselves. Claude
  Code reads it through `CLAUDE.md`. For any other, begin with "Read AGENTS.md first".
- The tests run in seconds, so an agent can check itself after each change.
- Both scripts work without the browser page, print plain progress, begin problems with
  `error:` or `CHECK:`, and exit with a non-zero code when they fail.

Things to say:

> Read AGENTS.md. Make an audiobook from books/my-book.epub. Show me the chapters first,
> then a sample in two voices, and wait for me to choose.

> Read AGENTS.md and docs/EXTENDING.md. Add support for .org files, following the recipe.
> Add a test, run all the tests, and show me the difference before you commit.

> The narrator says "Dr." wrongly in chapter 3 of this book. Find the rule responsible,
> write a failing test, fix it, and check with --preview that nothing else changed.

What makes it go well:

- **Ask for a failing test first,** then the fix.
- **Ask for one thing at a time,** and read the change before you accept it.
- **Listen for yourself.** An agent cannot hear the result. It can check the words and the
  length, not whether the voice sounds right. The same goes for whether a translation
  reads well to you.
- **Be careful with what it may do.** It can run commands on your computer. Nothing here
  needs administrator rights, so be suspicious if it asks for them.
- **Mind what leaves your computer.** The kit works offline, but most coding agents send
  what they read to their provider. If a book must stay private, do not let the agent open it.

When you add something others will extend, leave the next agent better off: add the trap
you hit to `AGENTS.md`, in a line or two.

## How a book moves through the code

| Step | Where | In → out |
| --- | --- | --- |
| Read | `kit/ebook.py`, `load()` | file → `Book(markdown, title, author, cover, ...)`, one `# ` heading per chapter |
| Cut up | `kit/translation.py`, `passages()` | Markdown → groups of paragraphs, up to `PASSAGE` bytes |
| Translate | `translate_all()` | passages → `[text, doubt]`, saved one by one |
| Write | `kit/epub.py`, `write()` | Markdown → EPUB |
| Choose chapters | `kit/narration.py`, `chapters_of()` | `Book` → `Document`, without the skipped ones |
| Make speakable | `kit/narrate/speech_text.py`, `speakable()` | "Dr. Lee, £3" → "Doctor Lee, 3 pounds" |
| Speak | `kit/narrate/pipeline.py`, `Narrator` | text → parts of about 3 minutes → one file |
| The page | `website/app/index.html` with `kit/web.py` | runs the two scripts and reads what they print |
| The page, without the kit | `website/app/engine.js` with `kit/browser.py` | runs the same Python and the models in the browser |

Markdown is the meeting point. Anything that can produce Markdown with chapter headings
can become an audiobook; anything that reads it can become an output.

## Read a new book format

✔ Example: Emacs Org files, which [pandoc](https://pandoc.org) already understands.

In `kit/ebook.py`, add it to both of these:

```python
PANDOC = {".docx": "docx", ".odt": "odt", ".rtf": "rtf", ".fb2": "fb2", ".org": "org"}
SUPPORTED = (".md", ..., ".org")
```

The command and the page both pick it up from there. A format pandoc does not know needs
its own `_from_xyz(path) -> Book` and a line in `_load()`. Raise `EbookError` with a
sentence the reader can act on when a file cannot be read.

**Check:** `audiobook.py book.org --list` shows the right chapters. Add a small file to the
odd books in `kit/tests.py`, with the number of chapters expected.

**Goes wrong:** forgetting that chapters must be level-1 headings, so the whole book
becomes one chapter.

## Fix words that are said wrongly

✔ For one book, no code is needed: `--lexicon names.json` with
`{"Hermione": "her-my-oh-nee"}`.

For every book, pick the place by the kind of thing:

| What | Where |
| --- | --- |
| Abbreviations | `_ABBREVIATIONS` in `kit/narrate/speech_text.py` |
| Units | `_UNITS`, same file |
| Symbols | `_SYMBOLS`, same file; longer ones first |
| Money, clock times, roman numerals | `kit/narrate/book_text.py` |
| Single words | `kit/narrate/data/lexicon.json` |

Example, for "Capt.":

```python
    (r"\bCapt\.(?=\s)", "Captain"),
```

**Check:**

```bash
.venv/bin/python -c "from kit.narrate import speakable; print(speakable('Capt. Ahab met Dr. Lee.'))"
```

**Goes wrong:** a rule that also hits ordinary text. `--preview` a whole book before and
after, and compare the two. Changed words are narrated again; the rest is reused.

## Skip other chapters

✔ `SKIP` in `kit/narration.py` is one pattern matched against whole chapter titles. Add a
title to it, such as `acknowledge?ments|`. `--list` names what was skipped. Be shy with
this: skipping something a reader wanted is worse than reading something dull.

## Use another translation model

Any model in GGUF format that [llama.cpp](https://github.com/ggml-org/llama.cpp) runs can
be tried. In `kit/translation.py`:

1. `MODELS`: a short name, the download address, and the file's SHA-256 (on Hugging Face
   it is shown on the file's page).
2. `SIZES`, `ABOUT`, `CARD` and `NEEDS`: what the user is told before downloading it, and
   what it needs to run, in GB.
3. `best_model()`: only if it should be chosen by itself on some machines.
4. `request_for()`: the wording is the one Hy-MT3 was trained on. Another model will
   probably want its own.
5. `kit/languages.py`: the languages, if they differ.

**Check:** `translate.py book.epub --model NAME --sample`, on a few languages. Then a whole
chapter, looking at the `CHECK:` lines.

**Goes wrong:** models that chat ("Sure, here is the translation"). Also, finished passages
are remembered by the request's text and the model's short name. If you replace a model's
file but keep its name, delete `.cache/translate/done/NAME.jsonl` or you get the old
translations back.

## Catch another kind of bad translation

`problem()` in `kit/translation.py` gets the source paragraphs and the reply. It returns
an empty text if all is well, or a short reason. A reply with a problem is tried again, and
the reason ends up in the `CHECK:` line if it does not improve. Test it without a model, the
way `kit/tests.py` does with a stand-in that gives scripted replies.

**Goes wrong:** checks that are too strict. Every false alarm costs extra tries, and long
books have thousands of paragraphs.

## Use another voice engine

✔ An engine is any object with these (`SpeechEngine` in `kit/narrate/engine.py`):

```python
class MyEngine:
    sample_rate = 24_000                       # must be this; resample if yours differs

    def synthesise(self, text, *, voice, speed, language):
        ...                                    # one-dimensional float32 numpy array, -1 to 1

    def count_tokens(self, text, *, language):
        return len(text)                       # sentences are grouped up to 400 of these

    def voices(self):
        return ["my_voice"]
```

Try it on a file without touching anything else:

```python
from kit.narrate import Narrator, Settings
Narrator(Settings(voice="my_voice", workers=1), engine=MyEngine()).render_file("book.md", "book.mp3")
```

To build it in for good, four places assume Kokoro: `get_engine()`, `_worker_init()` in
`pipeline.py` (each worker process loads its own engine), `ensure_models()` (the download),
and `kit/voices.py` (the samples). **Add the engine's name to the `voice` list in
`split_parts()`** as well: finished parts are found by a hash of it, and without that a
resumed book could mix two engines.

**A new voice or voice file must still be followed by the highlighting.** Run
`.venv/bin/python -m kit.voice_timing` (about 45 minutes for all 54 voices; name voices to do
only those). It records each voice's pauses in `kit/voice_timing.json`, and `kit.tests` replays
them, without the model, against `kit/narrate/timing.py` and the reader's matching. The tests
fail if a voice in `kit/voices.py` is not recorded, if the voice file changed since, or if a
voice cannot be followed. A new engine must also be added to that script.

## Audiobooks in another language

This is the largest change here, and is off on purpose: the text rules are English.
Kokoro has voices for several other languages. You would need to:

1. let `audiobook.py` accept the book (it refuses when `is_english()` says no);
2. return the right language from `english_for()` in `kit/narration.py`, which now always
   answers British or American English;
3. bypass or replace the English rules: `speakable()`, `book_text.py`, `lexicon.json`.
   Otherwise "3 km" is read as "three kilometres" in the middle of a Spanish sentence;
4. offer only that language's voices, on the page and in `kit/voices.py`.

Have someone who speaks the language listen before calling it done.

## Add an option

1. `audiobook.py` or `translate.py`: `parser.add_argument(...)`, and use it.
2. If it changes the sound, it must reach the `voice` list in `split_parts()`. If it
   changes the translation, it must be part of what `request_for()` returns. Otherwise a
   resumed book mixes old and new.
3. The page, if it belongs there: a field in `website/app/index.html`, its value in the object that
   `start()` sends there, and the matching piece of `command` in `start()` in `kit/web.py`.
   Values from the page are untrusted: check them against a list, or convert them, as
   the others are. Then use it in `kit/browser.py`, which gets the same object.
4. README.

Please do not add a third script to run. Two is a feature.

## Before you share it

- `.venv/bin/python -m kit.tests` passes, with a new case for what you changed.
- One short book from start to finish.
- `git status` shows no books, audio or personal files.
- New dependencies and downloads are in [THIRD_PARTY.md](../THIRD_PARTY.md).
- [CONTRIBUTING.md](../CONTRIBUTING.md) has the rest.

Your own copy can go wherever you like: the MIT licence lets you change it and keep the
changes to yourself.
