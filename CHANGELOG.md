# Changelog

## Unreleased

- **Bella is now the voice when you choose none** (Heart was). If a book was stopped halfway
  without a chosen voice, add `--voice af_heart` to carry on, or it starts again.
- The website's "Listen" button now works for all 28 English voices, each reading one long
  sentence. The front page can read its example in Bella's voice.
- Highlighting of an audiobook made elsewhere copes better with intros, talk after the book,
  faster or uneven narrators and long books, and is remembered, so a book opens ready again.
- The pages say who makes this, with a link.

- **Your own two books.** Under "Read", add the same book in another language to read the two side by side.
- **Your own audiobook** plays in the reader. Choose all its files at once if it is split. Sentences light up roughly in step, found from the pauses; "Fix" corrects a drift, and highlighting can be switched off.
- An audiobook's name now says its language: `book-en.m4b`. One made before keeps its name. Tried only on short samples.
- **Phones.** The reader now works on a phone held sideways and on very small screens.
- A file that cannot be read is no longer left among your books, and a damaged reader file says so. The book you had open stays open, and the page says when only one of several dropped files was taken.
- **How long it will take.** Your computer's speed is measured as it works and remembered. After
  one sample, the page and the terminal say how long the whole book takes before you start it.
  While it runs they show the time left, also for downloads and for the last joining step.
- **More books read properly.** PDFs keep their sentences around page headers and footnotes.
  Project Gutenberg texts and files with typed chapter titles are split into chapters.
  Footnote numbers are not read aloud. A damaged file is refused with a short reason.
  PDFs locked with AES encryption may still be refused.
- **A plainer page.** Fewer words, and "Just read it" is now "Read".
- **Turning the page moves the voice.** While a book is read to you, the next or previous page,
  or another chapter, is read from its start.
- **Night colours.** Every page turns dark when your computer does, with yellow headlines and
  the same red. The ☾ Night / ☀ Day button on each page overrides that, and is remembered.
- **A folder for each book.** The book, its samples, translations and audiobooks are kept
  together in `books/`, and the page shows the folders. Books already there are moved into
  theirs when the page next starts. What was made before is not made again.
- After a translation sample, "Hear this sample" reads all of it aloud, and the reader follows
  the voice in both languages.
- The books are in a panel at the side, with a picture for each kind of file and its language.
  Text and sound of the same thing open together. Nothing half made is shown.
- The models are now in `models/`; ones already downloaded are moved, not downloaded again.
- **It works in the browser, with nothing to install.** The website has the app: add a book,
  translate it, make the audiobook, read it side by side. The models are downloaded into your
  browser when you say so, and your book is not sent anywhere. Close the tab and it carries on
  later. Tried only in Chrome on an 8 GB Apple-silicon Mac, with a book of two short chapters.
  Not tried: Safari, Firefox, Windows, a whole novel.
- The kit and the website now have the same page. It takes one step at a time: add a book, try a
  sample, then make the whole one. Everything else is under "Options".
- A book already in English opens in the reader without being translated.
- The narrator says the titles Lt., Sgt., Capt., Col., Gen., Rev., Mme., Mlle. and Messrs. in full.
- A reader with the original and the translation side by side. The sentence being read
  aloud lights up in both, and pages turn with the voice or by swiping. It opens from the
  kit's page and works on the website with your own files. Tried in one browser (Chromium),
  on a chapter of four minutes.
- You choose the translation model. The page suggests one and shows its size, source and folder,
  offers only those your computer can run, and downloads nothing before you say so. Setup no longer
  downloads one by itself.
- One look for every page: the website, the reader, the kit's page and the voice list
  (`website/theme.css`).
- Both scripts now also write `BOOK.reader.json`, which the reader needs.
- Setup works on Linux older than Ubuntu 24.04, such as 22.04: it compiles the translation
  program there. Tried on Ubuntu 22.04 with an NVIDIA RTX 4090 and CUDA 12.4.

## 0.1.0 (2026-12-26)

First public version.

- `translate.py`: ebooks in 102 languages to English (or another language), as EPUB,
  Word or Markdown.
- `audiobook.py`: English ebooks to `.m4b` with chapters and cover, in 54 voices.
- One browser page for both.
- Interrupted work carries on where it stopped.
- Instructions for AI agents (`AGENTS.md`) and a guide to extending the kit.
- Setup for Mac, Windows and Linux. Windows and Linux are not yet tested on real
  machines.
