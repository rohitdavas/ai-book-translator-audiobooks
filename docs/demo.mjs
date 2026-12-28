// Makes the demo of the side-by-side reader: docs/demo.gif for the README and
// docs/demo.mp4, with sound, for posts. Needs Node 22, Chrome (or $CHROME) and ffmpeg.
//
//     node docs/demo.mjs
//
// The real reader runs in a hidden Chrome. Only the audio's clock is faked, so
// that each frame is taken at an exact time.
import {spawn, execFileSync} from 'node:child_process';
import {createServer} from 'node:http';
import {readFile, writeFile, mkdir, rm, stat} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';

const SECONDS = 20.4, FPS = 10;            // 20.4 s ends on a sentence
const WIDTH = 1280, HEIGHT = 720, SCALE = 1.5;  // MP4: 1920x1080; GIF: 1280x720
const BIGGER = 2;                          // presses of A+
const NOTE = 'A small model’s translation, not corrected.';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const site = path.join(root, 'website'), work = path.join(root, '.cache', 'demo');
const frames = path.join(work, 'frames'), profile = path.join(work, 'chrome');
const sound = path.join(site, 'reader', 'demo', 'kokoro-en.m4b');
const gif = path.join(root, 'docs', 'demo.gif'), mp4 = path.join(root, 'docs', 'demo.mp4');

const chromePath = process.env.CHROME || [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
].find(existsSync);
if (!chromePath) throw Error('Chrome was not found. Set CHROME to its program.');

const TYPES = {'.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
  '.json': 'application/json', '.m4b': 'audio/mp4'};
const server = createServer(async (request, reply) => {
  let file = decodeURIComponent(new URL(request.url, 'http://x').pathname);
  if (file.endsWith('/')) file += 'index.html';
  try {
    const body = await readFile(path.join(site, path.normalize(file)));
    reply.writeHead(200, {'content-type': TYPES[path.extname(file)] || 'application/octet-stream'});
    reply.end(body);
  } catch { reply.writeHead(404).end(); }
});

const sleep = ms => new Promise(done => setTimeout(done, ms));
let chrome, socket;
try {
  await new Promise(done => server.listen(0, '127.0.0.1', done));
  await rm(work, {recursive: true, force: true});
  await mkdir(frames, {recursive: true});

  chrome = spawn(chromePath, ['--headless=new', '--remote-debugging-port=0',
    `--user-data-dir=${profile}`, '--hide-scrollbars', '--mute-audio', '--no-first-run',
    'about:blank'], {stdio: 'ignore'});
  let port;
  for (let i = 0; !port; i++) {
    if (i > 100) throw Error('Chrome did not start.');
    await sleep(100);
    port = await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')
      .then(text => text.split('\n')[0], () => '');
  }
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((done, fail) => { socket.onopen = done; socket.onerror = fail; });

  let id = 0;
  const waiting = new Map();
  socket.onmessage = ({data}) => {
    const answer = JSON.parse(data), ask = waiting.get(answer.id);
    if (!ask) return;
    waiting.delete(answer.id);
    answer.error ? ask.fail(Error(answer.error.message)) : ask.done(answer.result);
  };
  const send = (method, params = {}) => new Promise((done, fail) => {
    waiting.set(++id, {done, fail});
    socket.send(JSON.stringify({id, method, params}));
  });
  const run = async expression => {
    const out = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description || 'script failed');
    return out.result.value;
  };
  const until = async expression => {
    for (let i = 0; !(await run(expression)); i++) {
      if (i > 100) throw Error(`Timed out waiting for: ${expression}`);
      await sleep(100);
    }
  };
  const painted = 'new Promise(d=>requestAnimationFrame(()=>requestAnimationFrame(d)))';

  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride',
    {width: WIDTH, height: HEIGHT, deviceScaleFactor: SCALE, mobile: false});
  await send('Emulation.setEmulatedMedia', {features: [
    {name: 'prefers-color-scheme', value: 'light'},
    {name: 'prefers-reduced-motion', value: 'reduce'}]});  // no page flip between frames
  // Keep hold of the reader's audio, to set its clock.
  await send('Page.addScriptToEvaluateOnNewDocument', {source:
    'const Real = Audio; window.Audio = function () { return window.voice = new Real(); };'});
  await send('Page.navigate', {url: `http://127.0.0.1:${server.address().port}/reader/`});
  await until('document.readyState === "complete" && !!document.querySelector("#demo")');
  await run('document.querySelector("#demo").click()');
  await until('!document.querySelector("#app").hidden && voice.readyState > 0');
  await run(`(async () => {
    for (let i = 0; i < ${BIGGER}; i++) document.querySelector('#more').click();
    const note = document.querySelector('#note');
    note.textContent = ${JSON.stringify(NOTE)}; note.hidden = false;
    note.style.cssText = 'font-size:18px;text-align:center';
    await document.fonts.ready;
    await new Promise(done => setTimeout(done, 300));  // pages are cut again after a change of room
    window.now = 0;
    Object.defineProperty(voice, 'currentTime', {get: () => now, set: t => { now = t; }});
    Object.defineProperty(voice, 'paused', {get: () => false});
    voice.onplay();
  })()`);

  const count = Math.round(SECONDS * FPS);
  for (let i = 0; i < count; i++) {
    await run(`now = ${(i / FPS).toFixed(3)}; ${painted}`);
    const {data} = await send('Page.captureScreenshot', {format: 'png'});
    await writeFile(path.join(frames, `${String(i).padStart(4, '0')}.png`), data, 'base64');
  }

  const ffmpeg = (...args) => execFileSync('ffmpeg', ['-v', 'error', '-y',
    '-framerate', String(FPS), '-i', path.join(frames, '%04d.png'), ...args], {stdio: 'inherit'});
  ffmpeg('-t', String(SECONDS), '-i', sound, '-map', '0:v', '-map', '1:a',
    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-r', '30',
    '-af', `afade=t=out:st=${SECONDS - 0.15}:d=0.15`, '-c:a', 'aac', '-b:a', '160k',
    '-t', String(SECONDS), '-map_chapters', '-1', '-movflags', '+faststart', mp4);
  ffmpeg('-vf', `scale=${WIDTH}:${HEIGHT}:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];` +
    '[b][p]paletteuse=dither=none:diff_mode=rectangle', '-loop', '0', gif);

  for (const file of [gif, mp4])
    console.log(`${path.relative(root, file)}  ${((await stat(file)).size / 1e6).toFixed(1)} MB`);
  if ((await stat(gif)).size >= 10e6) throw Error('The GIF is 10 MB or more.');
} finally {
  socket?.close();
  if (chrome && chrome.exitCode === null) {
    const gone = new Promise(done => chrome.once('exit', done));
    chrome.kill();
    await gone;
  }
  server.close();
}
