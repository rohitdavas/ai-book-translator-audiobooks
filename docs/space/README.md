---
title: AI Book Translator & Audiobooks
emoji: 📖
colorFrom: yellow
colorTo: red
sdk: static
app_file: index.html
short_description: Translate an ebook and hear it, in your browser
license: mit
thumbnail: https://rohitdavas.github.io/ai-book-translator-audiobooks/card.png
models:
  - tencent/Hy-MT3-1.8B
  - tencent/Hy-MT3-1.8B-GGUF
  - hexgrad/Kokoro-82M
  - onnx-community/Kokoro-82M-v1.0-ONNX
# Lets the app use several processor cores. website/isolate.js does this elsewhere, but Hugging
# Face sends a "sandbox" policy with it, so the browser will not start it.
custom_headers:
  cross-origin-embedder-policy: require-corp
  cross-origin-opener-policy: same-origin
  cross-origin-resource-policy: cross-origin
tags:
  - translation
  - text-to-speech
  - audiobook
  - ebook
  - webgpu
---

# AI Book Translator & Audiobooks

Give it an ebook in any of 102 languages: it comes back in English, and then as an audiobook,
with a reader that shows both languages side by side. Everything runs in your browser. No
account, no fee per book, and your book is not uploaded.

**[Open the app](app/)** ·
**[Code and the kit on GitHub](https://github.com/rohitdavas/ai-book-translator-audiobooks)**

## Models

- **Translation:** [Hy-MT3 1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) by Tencent
  (Q4_K_M), run by [wllama](https://github.com/ngxson/wllama).
- **Voice:** [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) by hexgrad
  ([ONNX files](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX)), run by
  [kokoro-js](https://github.com/hexgrad/kokoro/tree/main/kokoro.js).

## Before you start

- A computer with 8 GB of memory and a current Chrome or Edge with WebGPU. Phones can only use
  the reader.
- It downloads the translation model (1.3 GB) and the voice (326 MB), once each, when you press
  the button.
- The translation is a machine's: good for reading a book you otherwise could not. Audiobooks
  are in English only.
- **Tried so far only in Chrome on an 8 GB Apple-silicon Mac, with short books.** Not tried: a
  whole novel, Windows, Linux, Edge, Safari or Firefox.

Use books you have the right to use. If you share an audiobook, say that the voice is synthetic.

The code is MIT. The libraries in `lib/` and the models keep their own licences, some GPL-3.0:
see [lib/THIRD_PARTY.md](lib/THIRD_PARTY.md).
