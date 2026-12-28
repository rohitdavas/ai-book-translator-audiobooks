# Highlighting with an audiobook made elsewhere

The kit's own audiobooks carry the time of every sentence. For any other, the reader
(`website/reader/index.html`, between `// <match>` and `// </match>`) finds the pauses in the
sound and fits the sentences to them by their length. No model, nothing downloaded. A wrong
spot is corrected by pressing "Fix", then the sentence being heard.

It walks the sentences in order. A sentence may start at a pause or, when the narrator did not
stop, between two; the narrator's pace is learned on the way; talk before and after the book is
allowed for. What was heard and matched is kept in the browser (`MATCH` in the page: raise it
when the matching changes).

Measured on 28 December 2026. The 3.7-minute demo (40 sentences, the kit's own voice), also sped
up, slowed down and with 30 to 40 s of other talk before or after it: all 40 within 1 s, typically
0.04 s off. Before, talk before it left 10 right, after it 20, and 25% faster 4. Simulated books
of 2000 to 6000 sentences with pauses missing, uneven pace, skipped passages and extra talk: 89%
or more within 1.5 s. Simulations are not real narrators: not tried on a human one, music or a
whole real book. A 6000-sentence book takes about 7 s to match, once.

## Plan

1. Try it on real books read by people (public domain recordings), and fix what they show.
2. Measure pauses under music.
3. Only if pauses are not enough, a speech model, as an option.

## Languages

The audio may read either side of the book. The reader takes the side from the file's name
(`book-pl.m4b`), else the translation, and lets the listener change it. An audiobook's name ends
in its language; the kit's own are English (`book-en.m4b`). Pauses work for any language; how long
a sign takes to say differs, so Chinese and Japanese have their own pace. A speech model
must only be offered for the languages it was trained on.

## Tried and dropped: TinyAligner

[TinyAligner](https://github.com/krmanik/tiny-aligner), a 4 MB model for English and Chinese,
was built into the reader and removed. On the demo it was typically 0.08 s off against 0.04 s for
pauses, with the same worst case, and under noise no better. It cost a 25 MB download, and no
licence is stated for its weights.

If this is not enough (looked up on 28 December 2026, none tried):

| Option | Size | Licence |
| --- | --- | --- |
| [Zipformer 20M](https://k2-fsa.github.io/sherpa/onnx/index.html), speech recognition | 43 MB | Apache-2.0 |
| [Moonshine tiny](https://github.com/moonshine-ai/moonshine), speech recognition | under 190 MB | MIT (English) |

The MMS aligners are large and for non-commercial use only. [aeneas](https://github.com/readbeyond/aeneas)
compares the sound with its own voice reading the text.
