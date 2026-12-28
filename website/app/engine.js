// The engine for a browser on its own. It answers the same calls as the kit's server
// (kit/web.py), so the page does not know which of the two it is talking to.
import * as store from './store.js';
import { encoding } from './sound.js';

const here = name => new URL(name, import.meta.url);
const GITHUB = 'https://github.com/rohitdavas/ai-book-translator-audiobooks';
// The first visit loads twice, the second time able to use several cores (see isolate.js).
if (crossOriginIsolated) sessionStorage.removeItem('again');
else if (navigator.serviceWorker && !sessionStorage.getItem('again')) try {
  sessionStorage.setItem('again', 'yes');
  await navigator.serviceWorker.register(here('../isolate.js'));
  await navigator.serviceWorker.ready;
  location.reload(); await new Promise(() => {});
} catch { /* On one core, then. */ }

const VOICES = {
  chip: { device: 'webgpu', dtype: 'fp32', size: 325_532_232 },  // Takes about 3 GB of memory.
  cores: { device: 'wasm', dtype: 'fp32', size: 325_532_232 },  // About 1 GB.
  core: { device: 'wasm', dtype: 'q8', size: 92_361_116 },
};
const FRESH = 5;  // Requests before the translation model is started again: it keeps up to 100 MB from each.
const PROGRAMS = 21e6;  // What this site itself sends to run them, compressed.
const library = await (await fetch(here('library.json'))).json();
const adapter = await navigator.gpu?.requestAdapter().catch(() => null) ?? null;
const voiceKind = adapter && !adapter.info?.isFallbackAdapter && navigator.deviceMemory > 8 ? VOICES.chip : crossOriginIsolated ? VOICES.cores : VOICES.core;
const phone = navigator.userAgentData?.mobile || /iPhone|iPad|Android/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);

const gb = n => n < 1e9 ? `${Math.round(n / 1e6)} MB` : `${(n / 1e9).toFixed(1)} GB`;
const stem = name => name.replace(/\.[^.]+$/, '');

// --- workers -------------------------------------------------------------------------------------

class Helper {  // A worker that answers calls by name.
  constructor(file) {
    this.waiting = new Map(); this.last = 0;
    this.worker = new Worker(here(file), { type: 'module' });
    this.worker.onmessage = ({ data }) => {
      if (data.progress) return this.progress?.(...data.progress);
      const [ok, no] = this.waiting.get(data.id); this.waiting.delete(data.id);
      data.error === undefined ? ok(data.ok) : no(Error(data.error));
    };
    this.worker.onerror = e => this.end(e.message || 'A part of the page could not be loaded. Is the internet connection working?');
  }
  call(name, ...args) {
    if (this.ended) return Promise.reject(Error(this.ended));
    return new Promise((ok, no) => { this.waiting.set(++this.last, [ok, no]); this.worker.postMessage({ id: this.last, name, args }); });
  }
  end(why = 'stopped') {
    this.ended = why; this.worker.terminate();
    for (const [, no] of this.waiting.values()) no(Error(why));
    this.waiting.clear();
  }
}

let reading;
const python = () => (!reading || reading.ended ? reading = new Helper('python.js') : reading);

async function give(name) {  // A book, and what the reader knows about it, for Python.
  for (const each of [name, `${stem(name)}.reader.json`]) {
    const blob = await store.file(each);
    if (blob) await python().call('put', each, new Uint8Array(await blob.arrayBuffer()));
    else if (each === name) throw Error(`There is no book called ${name}`);
  }
}

const TYPES = { epub: 'application/epub+zip', m4b: 'audio/mp4', json: 'application/json', md: 'text/markdown' };
const type = name => TYPES[name.split('.').at(-1)] ?? 'application/octet-stream';

// --- the models ------------------------------------------------------------------------------------

let wllama;
async function manager() {
  const { ModelManager } = await import(here('../lib/wllama/index.js'));
  return new ModelManager({ allowOffline: true, logger: { debug() {}, log() {}, warn() {}, error() {} } });
}
async function translatorKept() {  // Bytes; all of them only once it is whole.
  try {
    const found = (await (await manager()).getModels({ includeInvalid: true })).find(m => m.url === library.translator.address);
    if (!found) return 0;
    return found.validate() === 'valid' ? library.translator.size : Math.min(library.translator.size - 1, found.files[0]?.metadata.contiguous ?? found.files[0]?.size ?? 0);
  } catch { return 0; }
}
const cached = async () => (await Promise.all((await caches.keys()).filter(k => /transformers|kokoro/.test(k)).map(k => caches.open(k))));
async function voiceKept() {
  const wanted = voiceKind.dtype === 'fp32' ? /\/model\.onnx$/ : /\/model_quantized\.onnx$/;
  for (const box of await cached()) for (const request of await box.keys()) if (wanted.test(new URL(request.url).pathname)) return voiceKind.size;
  return 0;
}

async function whyNot(kept) {
  const { size } = library.translator;
  if (phone) return 'phones and tablets close a page that needs this much memory. Use a computer';
  if (!navigator.gpu) return 'it needs WebGPU, which lets a page use the graphics chip. Try a current Chrome or Edge';
  if (!adapter) return 'the browser cannot use this computer’s graphics chip';
  if (adapter.info?.isFallbackAdapter) return 'it needs a graphics chip, and the browser found none';
  if (Math.min(adapter.limits.maxBufferSize, adapter.limits.maxStorageBufferBindingSize) < 1 << 28) return 'the graphics chip cannot hold pieces as large as it needs';
  if (navigator.deviceMemory && navigator.deviceMemory < 8) return `it needs a computer with 8 GB of memory; this one reports ${navigator.deviceMemory} GB`;
  const { quota = 0, usage = 0 } = await navigator.storage.estimate();
  if (kept < size && quota - usage + kept < size + 3e8) return `it needs ${gb(size + 3e8)} of storage, and the browser allows this site ${gb(Math.max(0, quota - usage))}. Free some disk space; a private window also allows less`;
  return '';
}

const LOADS = 'Kept in this browser, in its storage for this site. You can delete it at the bottom of this page.';
async function models() {
  const { size, page, about, name, label } = library.translator, kept = await translatorKept();
  return [
    { name, label, about, size, page, here: kept >= size, why_not: await whyNot(kept), suggested: true, kept: LOADS, program: PROGRAMS, program_from: 'this site' },
    { name: 'heavier', label: library.heavier.map(m => m.toUpperCase()).join(', '), size: 0, why_not: 'too heavy for a web page. With a strong graphics card, run the kit on your own computer. Its books open in the same reader', link: GITHUB },
  ];
}

async function keptHere() {
  const found = (await store.files()).map(f => ({ what: 'file', name: f.name, size: f.size }));
  const [translator, voice] = await Promise.all([translatorKept(), voiceKept()]);
  if (translator) found.push({ what: 'translator', name: 'Translation model', size: translator });
  if (voice) found.push({ what: 'voice', name: 'Voice model', size: voice });
  return found;
}

async function forget({ what, name }) {
  if (job?.state === 'running') throw Error('Wait for the book being made, or stop it first');
  if (what === 'file') {
    await store.remove('files', name);
    const beside = `${stem(name)}.reader.json`;
    if (!(await store.files()).some(f => f.name !== beside && stem(f.name) === stem(name))) await store.remove('files', beside);
  } else if (what === 'translator') {
    await (await manager()).clear();
  } else if (what === 'voice') {
    for (const key of await caches.keys()) if (/transformers|kokoro/.test(key)) await caches.delete(key);
  }
}

async function translator(note) {
  if (stopping) throw Error('stopped');
  const { Wllama } = await import(here('../lib/wllama/index.js'));
  const quiet = { debug() {}, log() {}, warn() {}, error() {} };
  const time = coming();
  wllama = new Wllama({ default: here('../lib/wllama/wllama.wasm').href }, { suppressNativeLog: true, logger: quiet, allowOffline: true });
  const mine = wllama;
  try {
    await mine.loadModelFromUrl(library.translator.address, { n_ctx: 4096, n_threads: 1, n_parallel: 1, n_ubatch: 256, progressCallback: ({ loaded, total }) =>
      note(loaded < total ? `Downloading the translation model: ${gb(loaded)} of ${gb(total)}${time(loaded, total)}` : 'Loading the translation model', loaded < total ? loaded / total : undefined) });
  } catch (error) {
    await mine.exit().catch(() => {});
    throw Error(plain(error, 'The translation model'));
  }
  return mine;
}

function plain(error, what) {
  const text = `${error?.name ?? ''} ${error?.message ?? error}`;
  if (/quota|storage is full|no space/i.test(text)) return `${what} does not fit in this browser’s storage. Free some disk space, or use a normal window if this is a private one`;
  if (/fetch|network|download|status/i.test(text)) return `${what} could not be downloaded. Check the internet connection and carry on; what has arrived is kept`;
  if (/memory|alloc|out of|device/i.test(text)) return `${what} did not fit in memory. Close other tabs and programs, then carry on`;
  return `${what} did not start: ${error?.message ?? error}`;
}

// --- the one job -------------------------------------------------------------------------------------

let fresh = '';  // A book just added and not read yet: not kept if it cannot be.
let job = null, stopping = false, awake = null, letGo = null, running = null, halt = null;
const unfinished = await store.get('notes', 'unfinished');
if (unfinished) job = { ...blank(unfinished), state: 'interrupted' };

function blank(asked) {
  return { kind: asked.kind, book: asked.book, sample: Boolean(asked.sample), state: 'running', note: 'Starting', error: '', done: 0, total: 0, checks: [], log: [] };
}

async function stayAwake() {
  try { if (job?.state === 'running' && document.visibilityState === 'visible') awake = await navigator.wakeLock?.request('screen'); } catch { /* Not allowed, such as on a low battery. */ }
}
document.addEventListener('visibilitychange', stayAwake);
addEventListener('beforeunload', e => { if (job?.state === 'running') e.preventDefault(); });

function left(seconds) {
  if (seconds < 90) return 'About a minute left';
  const minutes = Math.round(seconds / 60);
  return `About ${minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`} left`;
}

function coming() {  // How long a download still takes, from how fast it has come so far.
  let from, had;
  return (loaded, total) => {
    if (from === undefined) { from = performance.now(); had = loaded; }
    const took = (performance.now() - from) / 1000;
    return took < 3 || loaded <= had || loaded >= total ? '' : ` · ${left(took / (loaded - had) * (total - loaded)).toLowerCase()}`;
  };
}

class Clock {  // How fast this computer is, from the work done since it started.
  constructor(kind, all) { this.kind = kind; this.all = all; this.done = 0; this.spent = 0; }
  begin() { this.from = performance.now(); }
  async end(size) {
    this.spent += (performance.now() - this.from) / 1000; this.done += size; this.all -= size;
    if (this.spent < 20 && this.all) return '';
    const rates = await store.get('notes', 'rates') ?? {};
    await store.put('notes', 'rates', { ...rates, [this.kind]: this.done / this.spent });
    return this.all ? left(this.spent / this.done * this.all) : '';
  }
}

async function start(asked) {
  if (job?.state === 'running') throw Error('Another book is being made. Wait for it, or stop it first');
  if (asked.again) {
    asked = await store.get('notes', 'unfinished');
    if (!asked) throw Error('There is nothing to carry on with');
  }
  if (asked.kind === 'translate') { const why = await whyNot(await translatorKept()); if (why) throw Error(`The translation model does not run in this browser: ${why}`); }
  // One book at a time also when the page is open twice: each would load its own model.
  const alone = await new Promise(resolve => {
    if (!navigator.locks) return resolve(true);
    navigator.locks.request('making-a-book', { ifAvailable: true }, lock => { resolve(Boolean(lock)); return lock && new Promise(done => { letGo = done; }); });
  });
  if (!alone) throw Error('A book is being made in another tab of this browser');
  await store.put('notes', 'unfinished', asked);
  await navigator.storage.persist?.().catch(() => {});  // Asks the browser not to clear this by itself.
  job = blank(asked); stopping = false;
  const halted = new Promise((_, no) => { halt = () => { stopping = true; no(Error('stopped')); }; });
  halted.catch(() => {});
  const mine = job;
  stayAwake();
  // What a model was still busy with when it was stopped is dropped.
  running = Promise.race([asked.kind === 'translate' ? translate(mine, asked) : narrate(mine, asked), halted]).then(async made => {
    Object.assign(mine, made, { state: 'done', address: URL.createObjectURL(await store.file(made.output)) });
    if (asked.kind === 'audiobook') await store.removeAll('parts', mine.parts ?? []);
    if (!made.reused) await store.put('notes', 'made:' + made.output, { asked: await signature(asked), checks: made.checks });
    await store.remove('notes', 'unfinished');
  }).catch(error => {
    if (stopping) mine.state = 'stopped';
    else { mine.state = 'failed'; mine.error = error?.name === 'QuotaExceededError' ? 'The browser’s storage for this site is full. Delete something at the bottom of this page, then carry on' : error.message; console.error(error); }
  }).finally(async () => {
    await wllama?.exit().catch(() => {}); wllama = null;
    voice?.end(); voice = null;
    awake?.release().catch(() => {}); letGo?.(); letGo = null;
  });
}

async function keep(made) {
  for (const name of [made.output, made.read].filter(Boolean)) await store.save(name, new Blob([await python().call('take', name)], { type: type(name) }));
}
const noting = mine => (note, share) => { mine.note = note; mine.share = share; };

// Each book's files go together in one folder, named as kit/shelf.py names it.
function folderOf(name) {
  let stem = name.replace(/(\.reader\.json|\.[^.]+)$/, '').replace(/-sample$/, '');
  const code = library.codes.filter(c => stem.endsWith('-' + c) && stem.length > c.length + 1).sort((a, b) => b.length - a.length)[0];
  return code ? stem.slice(0, -code.length - 1) : stem;
}

// As kit/web.py lists them: no sample's audio whose text has since been written anew, and each
// reader file with the audio it names.
async function usable(files) {
  const names = new Set(files.map(f => f.name)), sounds = new Map();
  for (const { name } of files.filter(f => f.name.endsWith('.reader.json'))) {
    let audio = '';
    try { audio = JSON.parse(await (await store.file(name)).text()).audio; } catch { /* Damaged. */ }
    sounds.set(name, names.has(audio) ? audio : '');
  }
  const stale = name => /-sample\.(m4b|mp3)$/.test(name) && (sounds.get(name.replace(/\.\w+$/, '.reader.json')) ?? name) !== name;
  return files.filter(f => !stale(f.name)).map(f => ({ ...f, folder: folderOf(f.name), ...(sounds.has(f.name) && { sound: sounds.get(f.name) }) }));
}

// What each result was made from, so as not to make it twice.
const MATTERS = { translate: ['to', 'model', 'names', 'title', 'author', 'format', 'sample'], audiobook: ['voice', 'speed', 'title', 'author', 'format', 'sample'] };
const signature = async asked => JSON.stringify([asked.book, (await store.file(asked.book))?.size, ...MATTERS[asked.kind].map(k => String(asked[k] || '').trim())]);
async function madeBefore(mine, asked, output) {
  const there = !asked.fresh && await store.file(output);
  if (!there) return null;
  const record = await store.get('notes', 'made:' + output);
  if (record ? record.asked !== await signature(asked) : asked.sample) return null;
  const read = output.replace(/\.[^.]+$/, '.reader.json');
  // Translating a sample again writes its reader file anew: the voice has to be put back.
  if (asked.kind === 'audiobook' && asked.sample && JSON.parse(await (await store.file(read))?.text() ?? '{}').audio !== output) return null;
  const text = asked.kind === 'translate' && asked.sample ? (await there.text()).replace(/^---\n[\s\S]*?\n---\n/, '').replace(/^#+ /gm, '').trim() : '';
  return { output, read: await store.file(read) ? read : '', text, checks: record?.checks ?? [], reused: true };
}

async function translate(mine, asked) {
  mine.note = 'Reading the book';
  await give(asked.book);
  const { passages, output } = await python().call('plan_translation', asked);
  const before = await madeBefore(mine, asked, output);
  if (before) return before;
  const results = [];
  for (const { key } of passages) results.push(await store.get('passages', key));
  mine.total = passages.length; mine.done = results.filter(Boolean).length;
  const clock = new Clock('translate', passages.reduce((n, p, i) => n + (results[i] ? 0 : p.size), 0));
  let model, failures = 0, since = 0;
  const load = async () => {
    const before = clock.done ? mine.note : mine.done || mine.total === 1 ? 'Translating' : 'Translating the first page';
    model = await translator(noting(mine)); since = 0; noting(mine)(before);
  };

  const reply = async ({ ask, seed, limit }) => {
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        if (model && since >= FRESH) { await model.exit(); model = null; }
        model ?? await load();
        since++;
        const { choices: [said] } = await model.createChatCompletion({ messages: [{ role: 'user', content: ask }], max_tokens: limit, seed, ...library.translator.settings });
        failures = 0;
        return [said.message.content ?? '', said.finish_reason === 'stop'];
      } catch (error) {
        if (stopping || !model) throw error;
        mine.log.push(`The model stopped (${error.message}); starting it again`);
        await model.exit().catch(() => {}); model = null;
      }
    }
    if (++failures >= 4) throw Error('The translation model keeps failing. What is translated so far is kept. Close other programs, then carry on');
    return ['', false];
  };

  for (const [number, { key, size }] of passages.entries()) {
    results[number] ??= await store.get('passages', key);  // The same words twice in a book.
    if (results[number]) continue;
    clock.begin();
    if (!model) { const first = !clock.done; await load(); if (first) clock.begin(); }
    let said = await python().call('passage', number);
    while (said.ask) said = await python().call('answer', ...await reply(said));
    results[number] = [said.text, said.doubt];
    if (said.keep) await store.put('passages', key, results[number]);
    mine.done++;
    mine.note = await clock.end(size) || mine.note;
  }
  mine.note = 'Writing the book';
  const made = await python().call('finish_translation', results);
  await keep(made);
  return made;
}

let voice = null;
async function speaker(mine) {
  if (stopping) throw Error('stopped');
  voice = new Helper('voice.js');
  const time = coming();
  voice.progress = (loaded, total) => noting(mine)(loaded < total ? `Downloading the voice: ${gb(loaded)} of ${gb(total)}${time(loaded, total)}` : 'Loading the voice', loaded < total ? loaded / total : undefined);
  try { await voice.call('load', { model: library.voice.replace('https://huggingface.co/', ''), ...voiceKind }); }
  catch (error) { if (stopping) throw error; throw Error(plain(error, 'The voice')); }
}

async function narrate(mine, asked) {
  mine.note = 'Reading the book';
  await give(asked.book);
  const { parts, gap, output } = await python().call('plan_sound', asked);
  const before = await madeBefore(mine, asked, output);
  if (before) return before;
  const { name: codec, rate, frame } = await encoding();
  const keys = parts.map(p => `${voiceKind.dtype}:${codec}-${rate}:${p.key}`), done = [], lost = [];
  for (const key of keys) done.push(await store.get('parts', key));
  mine.total = parts.length; mine.done = done.filter(Boolean).length;
  const speed = Number(asked.speed) || 1;
  const clock = new Clock('audiobook', parts.reduce((n, p, i) => n + (done[i] ? 0 : p.size), 0) / speed);
  let failures = 0;

  const say = async text => {
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        if (!voice || voice.ended) { await speaker(mine); noting(mine)('Reading the first pages aloud'); }
        const said = await voice.call('say', { text, voice: asked.voice, speed: Number(asked.speed) || 1, careful: attempt === 2 });
        failures = said.samples.length ? 0 : failures + 1;
        if (failures > 3) throw Object.assign(Error('The voice fails on everything. Close other programs, then carry on'), { final: true });
        lost.push(...said.lost);
        return said.samples;
      } catch (error) {
        if (stopping || error.final || !voice || attempt === 2) throw error;
        mine.log.push(`The voice stopped (${error.message}); starting it again`);
        voice.end(); voice = null;
      }
    }
  };

  let quiet;
  for (const [number, part] of parts.entries()) {
    done[number] ??= await store.get('parts', keys[number]);
    if (done[number]) continue;
    if (!voice) await speaker(mine), noting(mine)('Reading the first pages aloud');
    clock.begin();
    const pieces = [], starts = []; let at = 0;
    for (const [text, after] of part.items) {
      const samples = await say(text);
      starts.push((await python().call('starts', text, samples)).map(s => s + at));
      pieces.push([samples, after]);
      at += samples.length / 24000 + after;
      mine.within = pieces.length / (part.items.length + 1);
    }
    const { data, ...sound } = await voice.call('encode', { pieces });
    if (stopping) throw Error('stopped');
    done[number] = { ...sound, starts: starts.map(list => list.map(s => s + sound.delay)), data: new Blob([data]) };
    await store.put('parts', keys[number], done[number]);
    mine.done++; mine.within = 0;
    mine.note = await clock.end(part.size / speed) || mine.note;
  }
  mine.note = 'Joining the parts';
  // Silence between chapters, from the middle of an encoded stretch of it.
  const { config } = done[0], frames = Math.round(gap * rate / frame);
  if (parts.some((p, i) => i && p.chapter !== parts[i - 1].chapter)) {
    quiet = await store.get('notes', `quiet-${codec}-${rate}`);
    if (!quiet) {
      if (!voice) await speaker(mine);
      const { data, sizes } = await voice.call('encode', { pieces: [[new Float32Array(0), gap + 1]] });
      const from = 8, skip = sizes.slice(0, from).reduce((a, b) => a + b, 0), kept = sizes.slice(from, from + frames);
      quiet = { sizes: kept, data: new Blob([data.slice(skip, skip + kept.reduce((a, b) => a + b, 0))]) };
      await store.put('notes', `quiet-${codec}-${rate}`, quiet);
    }
  }
  const pause = done.map((_, i) => i + 1 < parts.length && parts[i + 1].chapter !== parts[i].chapter);
  const made = await python().call('finish_sound', codec, config, frame, rate, frames, done.map((d, i) => ({ sizes: pause[i] ? [...d.sizes, ...quiet.sizes] : d.sizes, silence: pause[i], starts: d.starts })));
  const head = await python().call('take', made.output);
  await store.save(made.output, new Blob([head, ...done.flatMap((d, i) => pause[i] ? [d.data, quiet.data] : [d.data])], { type: 'audio/mp4' }));
  if (made.read) await keep({ read: made.read });
  mine.parts = keys;
  return { ...made, checks: lost.map(text => `could not be read aloud: ${text.slice(0, 90)}`) };
}

// --- what the page asks for ----------------------------------------------------------------------------

async function state() {
  const files = await store.files(), kept = await voiceKept();
  return {
    books: files.filter(f => library.formats.some(e => f.name.toLowerCase().endsWith(e)) && !/-sample\.\w+$/.test(f.name)).map(f => f.name),
    files: await usable(files),
    languages: library.languages, voices: library.voices, formats: library.formats,
    models: await models(), model: await translatorKept() >= library.translator.size ? library.translator.name : '',
    voice: { size: voiceKind.size, page: library.voice, here: Boolean(kept), kept: LOADS, program: PROGRAMS, program_from: 'this site',
      about: voiceKind === VOICES.core ? 'This browser lets the page use only one processor core, so reading aloud is slow: about twice as long as the audiobook lasts, or more.' : '' },
    saves: { translate: ['epub', 'md'], audiobook: ['m4b'] }, rates: await store.get('notes', 'rates') ?? {}, kept: await keptHere(), job,
  };
}

export async function call(path, body) {
  const url = new URL(path, location.href), name = url.searchParams.get('name');
  switch (url.pathname) {
    case '/api/state': return state();
    case '/api/job': return job;
    case '/api/book':
      try { await give(name); return await python().call('details', name); }
      catch (error) { if (name === fresh) await store.remove('files', name); throw error; }
      finally { fresh = ''; }
    case '/api/upload': {
      const safe = await python().call('safe_name', name);
      let free = safe;
      for (let n = 2; await store.file(free) && !await same(await store.file(free), body); n++) free = safe.replace(/(\.[^.]+)$/, `-${n}$1`);
      if (!await store.file(free)) fresh = free;
      await store.save(free, new Blob([await body.arrayBuffer()], { type: type(free) }));
      return { book: free };
    }
    case '/api/read': {
      await give(body.book);
      if (body.other) await give(body.other);
      const made = await python().call('read_as_is', body);
      await keep(made);
      return made;
    }
    case '/api/start': await start(body); return job;
    case '/api/stop':
      if (job?.state === 'running') { halt(); await running; }
      return job;
    case '/api/forget': await store.remove('notes', 'unfinished'); job = null; return null;
    case '/api/delete': await forget(body); return state();
  }
  throw Error('Not found');
}

async function same(a, b) {
  if (a.size !== b.size) return false;
  const [x, y] = (await Promise.all([a.arrayBuffer(), b.arrayBuffer()])).map(b => new Uint8Array(b));
  return x.every((v, i) => v === y[i]);
}

export const address = async name => URL.createObjectURL(await store.file(name));
export const reader = file => `../reader/?here=${encodeURIComponent(file)}`;
