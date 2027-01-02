# AI Book Translator & Audiobooks

[![tests](https://github.com/rohitdavas/ai-book-translator-audiobooks/actions/workflows/tests.yml/badge.svg)](https://github.com/rohitdavas/ai-book-translator-audiobooks/actions/workflows/tests.yml)

<p align="center"><img src="website/icon.svg" width="220" alt="A book in another language turning into an English book, then into sound"></p>

**Read and listen to books that were never translated.** Give it an ebook in any of 102
languages: it comes back in English, and then as an audiobook. It runs in your browser or
with the kit on your own computer, using open models: no account, no fee per book, and your
books are never uploaded.

https://github.com/user-attachments/assets/c5daf58c-81fb-418f-aa05-611d0f1caf96

*Press play for sound: a Japanese book and its English translation, read aloud. A small model’s translation, not corrected.*

**[Start here: open the app](https://rohitdavas.github.io/ai-book-translator-audiobooks/app/)** ·
**[See the reader](https://rohitdavas.github.io/ai-book-translator-audiobooks/reader/)** ·
**[Hear the voices](https://rohitdavas.github.io/ai-book-translator-audiobooks/)** ·
**[Set up the kit](#the-kit)** ·
**[On Hugging Face](https://huggingface.co/spaces/rohitdavas/ai-book-translator-audiobooks)** ·
**[Watch the videos](https://www.youtube.com/playlist?list=PLPplCrYMLkMI)** ([what each one covers](docs/YOUTUBE.md))

**This project is AI first.** It was written with an AI coding agent, and is made to be
used and extended through one: open the folder in your agent and say what you want.
[More on that below](#ai-first). Everything also works by hand, with no agent at all.

| | Goes in | Comes out |
| --- | --- | --- |
| `translate.py` | an ebook in any of 102 languages | the same book in English, as an EPUB |
| `audiobook.py` | an ebook in English | an audiobook (`.m4b`) with chapters and cover |

**Read your translated book in [Lull](https://rohitdavas.github.io/lull/)**,
a quiet reader in your browser from the same maker. Open the EPUB and it remembers your
place. No account, and the file is not uploaded.

**Contents:** [In your browser](#in-your-browser) · [The kit](#the-kit) · [Is it for you?](#is-it-for-you) ·
[Setup](#setup) · [Translating](#translating) · [Making an audiobook](#making-an-audiobook) ·
[Reading side by side](#reading-both-side-by-side) ·
[What to expect](#what-to-expect) · [How it works](#how-it-works) ·
[AI first](#ai-first) ·
[Sources and further reading](#sources-and-further-reading) ·
[Contributing](#contributing) · [Support](#support) · [Licence](#licence)

## In your browser

[Open the app](https://rohitdavas.github.io/ai-book-translator-audiobooks/app/):
add an ebook, translate it, make the audiobook, read it side by side. Nothing to install.

- **You need** a computer with 8 GB of memory and a graphics chip that a current Chrome or
  Edge can use (WebGPU). The page says so if yours will not do. Phones can only use the reader.
- **It downloads** the translation model (1.3 GB) and the voice (326 MB), each
  once and only when you press the button. They come from Hugging Face and stay in your
  browser until you delete them, at the bottom of the page.
- **Your books stay in your browser** too. Download what you want to keep.
- **You can close the tab.** Open the page again and press "Carry on". The tab has to stay
  open for the work to go on.
- **It reads** EPUB, Kindle, PDF, Word, HTML, Markdown and text.

It has the smallest translation model and 28 English voices. For the heavier models, more
formats and an even volume, use the kit. Its books open in the same reader.

## The kit

The same page, run by programs on your own computer. On a Mac with Apple silicon, with
Python 3.10-3.13 and `ffmpeg` (`brew install ffmpeg`):

```bash
git clone https://github.com/rohitdavas/ai-book-translator-audiobooks.git
cd ai-book-translator-audiobooks
./setup.sh
python3 translate.py     # a book in another language -> English
python3 audiobook.py     # an English book -> audiobook
```

![The app: an open book, with the title on the left page and a translated sample on the right](website/page.jpg)

Each script opens the page in your browser: add the book, try a
sample, then make the whole one. Title, author, speed and format are under "Options". Each book has its own folder in `books/`, holding the book and all that is made of it, and the page shows these folders. What is there already is not made again, unless you press "Make it again". Commands in a terminal still make it again. On [Linux](#linux) and
[Windows](#windows) the setup differs a little.

The same without the page:

```bash
python3 translate.py book.epub       # -> book-en.epub
python3 audiobook.py book-en.epub    # -> book-en.m4b
```

## Is it for you?

**It does well**

- Novels and other plain prose, in EPUB, Kindle, Word, HTML, text and more.
- Long jobs. Stop it, or lose power, and it carries on from where it was.
- Privacy. The internet is used only to download the programs and models.
- Modest computers. It was built on a laptop with 8 GB of memory.

**It does less well**

- The translation is a machine's. It is good for reading a book you otherwise could
  not; it is not a literary translation. Heavier models read better.
- The narrator is one steady voice. It does not act out characters.
- PDFs with columns, tables or footnotes often come out muddled. Prefer an EPUB.
- Pictures and footnotes are left out of translations.
- Books with DRM (most Kindle and many shop purchases) and scanned pages cannot be read.
- Audiobooks are in English only.

**How far it has been tested.** The kit, on an Apple-silicon Mac with short books: 13 file
formats, killed and resumed at every stage. On Ubuntu 22.04 with an NVIDIA card, the setup
and the smallest model. **Not yet tested:** the Windows setup, the 30B model, and a
full-length novel from start to finish. The app in the browser has been tried only in Chrome
on an 8 GB Apple-silicon Mac, with a book of two short chapters. Reports of any of these, good or bad, are very welcome.

## Setup

Everything goes into this folder (`.venv/`, `.cache/` and the models in `models/`). To uninstall, delete it.

### Mac

`./setup.sh`, as above. It downloads about 350 MB. The first translation asks which
model you want and downloads that too (from 1.9 GB). Translation needs Apple silicon.

### Linux

You need 64-bit (Intel/AMD) Linux, best Ubuntu 24.04 or newer, or another system with
glibc 2.38+. On an older one, such as Ubuntu 22.04, setup compiles llama.cpp itself, which
takes 5 to 30 minutes longer. For that it needs `git`, `cmake` and `g++`, and with an
NVIDIA card also the [CUDA toolkit](https://developer.nvidia.com/cuda-downloads), 12 or newer.

```bash
./setup.sh
```

It never uses sudo. It fetches Python, ffmpeg, the voice model, llama.cpp and the
program that runs translations on your NVIDIA card, and warns if it cannot use the
card. Allow about 25 GB of disk for a 24 GB card. Without a card it still works, slowly.

To set up a Linux machine from another computer over SSH, run this instead. It copies
this folder there first, including your books and voice samples:

```bash
./to_linux.sh user@machine
```

If the connection drops later, a book started from the page keeps going.

### Windows

Double-click `setup.bat`. It needs nothing installed beforehand except the NVIDIA
driver, if you have such a card, and downloads about 1 GB. Then, wherever this page
says `python3`, write `.venv\Scripts\python`.

### Which translation model

The first time you translate, the page suggests a model and says how big it is. "Details"
shows where it comes from and the folder it is saved in, and "Options" the other models that
your computer can run. Nothing is downloaded before you press a button. To remove one, delete its file.

| Model | Download | Suggested for |
| --- | --- | --- |
| `1.8b` | 1.9 GB | Macs, and computers without an NVIDIA card |
| `7b` | 4.2 GB | NVIDIA cards with 8 GB |
| `7b-q8` | 8.7 GB | NVIDIA cards with 12 GB |
| `30b` | 19.5 GB | NVIDIA cards with 24 GB |

Without the page, choose with `--model` on `translate.py`. A Mac with 16 GB of memory or more
can also run `7b`, and one with 24 GB `7b-q8`; neither has been tried on such a Mac.

## Translating

Formats: `.epub` `.mobi` `.azw3` `.docx` `.odt` `.rtf` `.fb2` `.html` `.txt` `.md` `.pdf`.
The book's language is detected; `python3 translate.py --languages` lists all 102.

- `--sample` translates the first page or so, to `book-en-sample.md`.
- `--to German` translates into another language than English.
- `--title "The Doll"`: worth giving, as titles are often translated badly.
- `--names names.json` keeps names as you want them: `{"Józio": "Jozio"}`
- `-o book.docx` or `-o book.md` for Word or Markdown. To correct the text by hand, use
  `.md`, then narrate that file.

Passages that look doubtful are listed at the end. One that cannot be translated stays
in its own language, so nothing goes missing.

**To read the result**, any EPUB reader will do. [Lull](https://rohitdavas.github.io/lull/)
needs nothing installed:
open the page and choose `book-en.epub` (or the `.md`). It has sepia, light and dark themes,
keeps highlights, works offline after the first visit, and keeps your books in your browser.
It is [open source](https://github.com/rohitdavas/lull) too.

## Making an audiobook

- `--sample` reads about a minute, to judge the voice. Like a translation sample, it opens in the reader. After a translation sample, "Hear this sample" in the page reads it aloud.
- `--voice bm_george`, or a blend: `--voice "af_heart:0.7,bf_emma:0.3"`. The first
  letters are accent and gender: `af` American female, `bm` British male. To hear all
  54, run `.venv/bin/python -m kit.voices` and open `voices/index.html`.
- `--speed 1.1`
- `--list` shows the chapters; `--chapters 2-5` reads only those.
- `--preview` prints exactly what will be spoken.
- `--lexicon names.json` fixes mispronounced names: `{"Hermione": "her-my-oh-nee"}`
- `--keep-all` also reads the contents page, copyright, index and notes, which are
  otherwise skipped (and named on screen).
- `--markdown book.md` writes the text out. Fix it by hand, then narrate `book.md`.
- `-o book.mp3` gives an MP3 instead (also `.flac`, `.wav`).

## Reading both side by side

The original is on one page and the translation on the other, sentence by sentence. With
an audiobook, the sentence being read lights up in both and the pages turn by themselves.
Without one, swipe, use the arrow keys, or press the arrows (on a phone, tap the side of the page).

- **In the app:** press "Read side by side" or "Read along" when a book is done.
- **With the kit:** start either script without a book. Its page lists your books under
  "Your books"; press "Read" beside one.
- **Two books you already have** (an original and its translation): choose "Read" in the app, add one,
  then "Add its other language". Sentences are matched by their length, so they can slip in places.
- **Your own audiobook** plays in the reader, lighting sentences roughly in step, found from its pauses
  ([how](docs/ALIGNMENT.md)). If it drifts, press "Fix", then the sentence you hear, or switch highlighting off. If it is split
  into several files, choose them all at once: they play in the order of their names.
- **A book already in English:** choose "Read" in the app. No audiobook is needed and
  nothing is translated; the English runs across both pages. Make the audiobook too to hear it.
- **On the [website](https://rohitdavas.github.io/ai-book-translator-audiobooks/reader/):**
  choose the two files yourself, on a phone too. They stay on your device: nothing is uploaded.

Both scripts write what it needs beside the book: `book-en.reader.json`, with both
languages and the time of every sentence. For a book made with an earlier version, run
`translate.py` again: it only takes a moment, as finished passages are kept. Then make the
audiobook again if you want the voice.

An English book with an audiobook can be read along too, without an original. Which
sentence belongs to which is worked out from their lengths, and when it is spoken from the
pauses, so now and then the light is a sentence off.

## What to expect

- **Speed.** Narrating on an 8 GB Apple-silicon MacBook ran about 3.3 times faster than
  listening, so a 10-hour book should take roughly 3 hours. The last step, evening out
  the volume, takes about 5 minutes for 4 hours of audio. Your own computer's speed is
  measured as it works: after a sample you are told how long the whole book takes, and
  while it runs, how long is left.
- **Interruptions.** Run the same command again, or press "Carry on" on the page. A
  translation loses at most the passage it was on, an audiobook about three minutes of
  sound per worker. Changing the voice or speed starts the narration again.
- **Memory.** Allow about 1 GB for each narration worker; `--workers 1` if the computer
  struggles.
- **One book at a time.** A second one is refused until the first is done.
- **Sleep.** The computer is kept awake, but closing a laptop's lid still pauses it.

In the browser it is slower. On the same laptop, a page or so of translation takes 25 seconds
to a minute, depending on what else is running. A novel should take three to seven hours, and
its audiobook one to two times as long as listening to it. The page works out the time left on
your own computer.

## How it works

```
any ebook ─► text with chapters ─► passages ─► Hy-MT3, run by llama.cpp ─► English EPUB
English ebook ─► text with chapters ─► speakable text ─► Kokoro ─► ffmpeg ─► .m4b
```

1. **Reading** (`kit/ebook.py`): every format becomes plain text with one heading per
   chapter, using the book's own table of contents where there is one.
2. **Translating** (`kit/translation.py`): passages of a paragraph or more, each sent
   with the text before it for context. Replies are checked for being cut off, empty or
   still in the original language, and tried again.
3. **Speaking** (`kit/narrate/`): "£3.50", "Chapter IV" and "Dr." are written out as
   they are said, then Kokoro reads them in parts of about three minutes.
4. **Joining**: ffmpeg evens out the volume and adds chapters, title and cover.

The app runs steps 1 to 3 with the same Python files, by
[Pyodide](https://pyodide.org), and the models with [wllama](https://github.com/ngxson/wllama)
and [kokoro-js](https://github.com/hexgrad/kokoro/tree/main/kokoro.js). The browser encodes
the sound, and `kit/m4b.py` joins it without evening out the volume.

```
translate.py    ebook -> translated ebook
audiobook.py    English ebook -> audiobook
setup.sh        setup for Mac and Linux
setup.bat       setup for Windows
to_linux.sh     copy the project to a Linux machine and set it up there
books/          one folder for each book, with what is made from it (never committed)
models/         the voice and translation models (never committed)
kit/            how it works inside; nothing here needs running by hand
AGENTS.md       instructions for AI coding agents
docs/           how to extend it
website/        the project's website, the app and the reader (used by the kit too)
```

## AI first

What that means here:

- **Written with AI.** The code, tests and these documents were largely written by Claude,
  Anthropic's AI model, directed by a person. Judge it as you would any code from someone
  you do not know: read it, run the tests, and see
  [how far it has been tested](#is-it-for-you).
- **Made for agents to use.** [AGENTS.md](AGENTS.md) teaches a coding agent how to turn a
  book into an audiobook, when to stop and ask you, and what to check.
- **Made for agents to extend.** [docs/EXTENDING.md](docs/EXTENDING.md) has step-by-step
  recipes for new book formats, voices, translation models and options, for you or your
  agent, with things to say to it.

For example, tell your agent:

> Read AGENTS.md. Make an audiobook from books/my-book.epub. Show me the chapters first,
> then a sample in two voices, and wait for me to choose.

The models run on your computer. Your coding agent is a separate thing: most send
what they read to their provider, so keep that in mind with a private book.

## Sources and further reading

**The models**

- **Hy-MT3**, Tencent's translation model:
  [paper](https://arxiv.org/abs/2611.27673) ·
  [project](https://github.com/Tencent-Hunyuan/Hy-MT3) · downloads:
  [1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF),
  [7B](https://huggingface.co/tencent/Hy-MT3-7B-GGUF),
  [30B](https://huggingface.co/tencent/Hy-MT3-30B-A3B-GGUF), and a
  [smaller 7B](https://huggingface.co/Xylolabs/Hy-MT3-7B-GGUF) made by Xylolabs
- **Kokoro-82M**, the voice, by hexgrad:
  [model card](https://huggingface.co/hexgrad/Kokoro-82M) ·
  [the voices, graded](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) ·
  [code](https://github.com/hexgrad/kokoro)
- **StyleTTS 2**, the research Kokoro builds on:
  [paper](https://arxiv.org/abs/2306.07691) ·
  [code](https://github.com/yl4579/StyleTTS2)

**The programs that do the work**

- [llama.cpp](https://github.com/ggml-org/llama.cpp) runs the translation model
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) and
  [ONNX Runtime](https://onnxruntime.ai) run the voice
- [espeak-ng](https://github.com/espeak-ng/espeak-ng) works out pronunciation
- [ffmpeg](https://ffmpeg.org) makes the audio files
- [pandoc](https://pandoc.org), [mobi](https://github.com/iscc/mobi) and
  [pypdf](https://github.com/py-pdf/pypdf) read the ebooks

[THIRD_PARTY.md](THIRD_PARTY.md) has the full list with licences.

**Similar projects**, if this one does not suit you

- [ebook2audiobook](https://github.com/DrewThomasson/ebook2audiobook): many voice engines and languages, voice cloning
- [audiblez](https://github.com/santinic/audiblez): ebooks to audiobooks
- [abogen](https://github.com/denizsafak/abogen): audiobooks with matching captions
- [epub2tts](https://github.com/aedocw/epub2tts): EPUB or text to audiobook

**Books you may freely use** (check the rules of your own country)

- [Project Gutenberg](https://www.gutenberg.org): many languages
- [Standard Ebooks](https://standardebooks.org): carefully made English EPUBs
- [Wolne Lektury](https://wolnelektury.pl): Polish
- [Aozora Bunko](https://www.aozora.gr.jp): Japanese
- [LibriVox](https://librivox.org): audiobooks read by people, if you would rather have that

## Contributing

Bug reports, test results from other machines and code are welcome, written by you or with
an AI agent: see [CONTRIBUTING.md](CONTRIBUTING.md). Please follow the
[code of conduct](CODE_OF_CONDUCT.md), and report security problems as
[SECURITY.md](SECURITY.md) describes.

## Support

The project is free and stays free. If it gave you a book you could not read before, you can
[sponsor it on GitHub](https://github.com/sponsors/rohitdavas) or
[buy me a coffee](https://buymeacoffee.com/rohitdavas). A star, a test report from
your computer or a word to another reader help just as much.

## Licence

The code is under the [MIT licence](LICENSE). Parts it installs have their own:
espeak-ng, phonemizer and the Kindle reader `mobi` are GPL-3.0, so if you pass on this
kit together with them, for example as a packaged app, the GPL's terms apply to that
package. The models are Apache-2.0. Details are in [THIRD_PARTY.md](THIRD_PARTY.md).

**Respect the books.** Owning an ebook does not by itself give you the right to publish
a translation or an audiobook of it. Use books in the public domain, books whose licence
allows it, or keep the result to yourself as far as your law permits. If you share an
audiobook, say that the voice is synthetic.
