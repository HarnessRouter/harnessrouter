#!/usr/bin/env node
// Record a Start demo's first run again, and derive it into the console's recordings
// (ui/src/components/hrui/start/recorded.ts, ui/public/demos/<slug>/<ranAt>/).
//
// A demo task saved unchanged plays the real run recorded for its first request instead of running it (start/replay.ts).
// When a demo's agent harness or model changes, its recording has to be made again on the new pair, so what plays is a
// real run of exactly what the demo shows. This is that recording, in one command:
//
//   source <your creds>      # BASE (the instance's address), HR_USER, HR_PASS: the console's sign-in, from the
//                            # environment only; never on the command line, never printed
//   node scripts/record-demo.mjs <demo index>            # e.g. 0, the Product images demo
//
// What it does, as a person signed in to the console would:
//   1. signs in to BASE, and makes a setup from the demo's template (recorded.ts DEMO_TEMPLATES: its name, instructions
//      and skills) on the demo's current pair (demos.ts DEMOS: base and model), the way the console saves a demo, and
//      checks the pair is one this instance can run;
//   2. sends the demo's first request (the request its recordings carry) through the console's own route
//      (POST /api/harness/v1/responses, stream: true) and reads the stream frame by frame, keeping each event with its
//      ms offset from the request;
//   3. downloads every file the answer cites (its container file citations), through the console's own route;
//   4. deletes what it made, by the ids it read back as it made them (the task, the setup, and the memory the instance
//      gave the setup, read when it is made and again after the turn); every id is written to <raw>/made.json first, so `--cleanup <raw>/made.json`
//      finishes the job after a run that was stopped;
//   5. derives the run: the events exactly as received, except that sandbox paths read relative (the task's folder) or
//      as ~ (the agent's home), the run's own ids are replaced (its task reads `recorded`, its response
//      `resp_recorded_<demo>`, its items `<kind>_recorded_<n>`, its files `recorded-file-<n>`, each file's address its
//      kept copy), and its trace and costs are left out; the files are kept under ui/public/demos/<slug>/<ranAt>/.
//      The run is added at the end of RECORDED and DEMO_TEMPLATES[demo] becomes the setup it ran on. Every run already
//      there stays byte for byte: a setup saved from one names it (`source` demo:<i>@<ranAt>) and keeps playing it.
//
// Other inputs: PW (the playwright package's directory, when `playwright` does not resolve from here), RAW (where the
// raw capture goes; default a new folder in the system's temp dir, readable by you alone), REQUEST (a request other than
// the one the demo's recordings carry). `--record-only` stops after the capture, to read it before anything is written;
// `--derive <raw dir>` then derives from that capture (or again from any capture) without running anything.
// The raw capture holds the run's own ids and paths: it is never committed.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const REC_TS = path.join(ROOT, 'ui/src/components/hrui/start/recorded.ts');
const DEMOS_TS = path.join(ROOT, 'ui/src/components/hrui/start/demos.ts');
const PUBLIC = path.join(ROOT, 'ui/public');
const args = process.argv.slice(2);
const log = (...a) => console.log('[record-demo]', ...a);

// ── what the repository says about the demo ─────────────────────────────────────────────────────────────────────────
function demoTemplates(text) {
  const a = text.indexOf('export const DEMO_TEMPLATES: DemoTemplate[] = ');
  const b = text.indexOf('\n];\n', a);
  if (a < 0 || b < 0) throw new Error('recorded.ts: DEMO_TEMPLATES not found');
  const start = a + 'export const DEMO_TEMPLATES: DemoTemplate[] = '.length;
  return { list: JSON.parse(text.slice(start, b + 2)), start, end: b + 2 };
}
function demoPair(i) {
  const src = fs.readFileSync(DEMOS_TS, 'utf8');
  const body = src.slice(src.indexOf('export const DEMOS'));
  const pairs = [...body.matchAll(/base: '([^']+)', model: '([^']+)'/g)].map((m) => ({ base: m[1], model: m[2] }));
  if (!pairs[i]) throw new Error(`demos.ts: no demo ${i}`);
  return pairs[i];
}
/** The request the demo's recordings carry (the newest run's). */
function demoRequest(text, i) {
  const runs = [...text.matchAll(/\n\{\n  demo: (\d+),\n  ranAt: (\d+),[\s\S]*?\n  request: ("(?:[^"\\]|\\.)*"),/g)]
    .filter((m) => Number(m[1]) === i).sort((x, y) => Number(y[2]) - Number(x[2]));
  if (!runs.length) throw new Error(`recorded.ts: no run of demo ${i} to take its request from (set REQUEST)`);
  return JSON.parse(runs[0][3]);
}
const slugOf = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

// ── the run, recorded ───────────────────────────────────────────────────────────────────────────────────────────────
async function record(demo, rawDir) {
  const BASE = (process.env.BASE || '').replace(/\/$/, '');
  if (!BASE || !process.env.HR_USER || !process.env.HR_PASS) throw new Error('BASE, HR_USER and HR_PASS must be in the environment');
  const text = fs.readFileSync(REC_TS, 'utf8');
  const tpl0 = demoTemplates(text).list.find((t) => t.demo === demo);
  if (!tpl0) throw new Error(`recorded.ts: DEMO_TEMPLATES has no demo ${demo}`);
  const pair = demoPair(demo);
  const request = process.env.REQUEST || demoRequest(text, demo);
  const PW = process.env.PW;
  const { chromium } = await import(PW ? path.join(PW, 'index.mjs') : 'playwright');
  const made = { base: BASE, harness: '', session: '', memories: [] };
  const madePath = path.join(rawDir, 'made.json');
  const keepMade = () => fs.writeFileSync(madePath, JSON.stringify(made, null, 1), { mode: 0o600 });
  keepMade();
  const b = await chromium.launch();
  try {
    const page = await (await b.newContext()).newPage();
    await page.goto(`${BASE}/login`);
    await page.waitForTimeout(800);
    if (page.url().includes('/login')) {
      await page.fill('#sh-user', process.env.HR_USER);
      await page.fill('#sh-pass', process.env.HR_PASS);
      await page.click('button[type="submit"]');
      await page.waitForURL((u) => !u.toString().includes('/login'), { timeout: 60000 });
    }
    const api = (m, p, body) => page.evaluate(async ([m, p, body]) => {
      const r = await fetch('/api/harness' + p, { method: m, headers: { 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined, cache: 'no-store' });
      let j = null; try { j = await r.json(); } catch { /* none */ }
      return { status: r.status, j };
    }, [m, p, body]);

    // 1. the setup, as the console saves a demo (start/build.ts create, lib/harness.ts harnessBody)
    const skills = (tpl0.skills || []).map((s) => ({ ...s.skill, id: 'skl_' + crypto.randomUUID().replace(/-/g, ''), enabled: s.skill.enabled !== false }));
    const c = await api('POST', '/v1/harnesses', {
      name: tpl0.name, base: pair.base, base_label: pair.base, default_model: pair.model, system_prompt: tpl0.instructions,
      mcp_servers: [], skills, disabled_tools: [], plugins: [], max_step: null, timeout_seconds: null, reasoning_effort: null,
      additional_headers: [], env: {}, environment: '',
    });
    if (c.status >= 300 || !c.j?.id) throw new Error(`the setup was not made: ${c.status} ${JSON.stringify(c.j).slice(0, 300)}`);
    made.harness = c.j.id; keepMade();
    // the memory the instance made for the setup: its default, read now and again after the turn (the turn is observed
    // into whatever is the default then), each one kept to delete; never another memory the setup may reach
    const ownMemory = async () => {
      const m = (await api('GET', `/v1/harnesses/${made.harness}/memories`)).j?.default_memory_id || '';
      if (m && !made.memories.includes(m)) { made.memories.push(m); keepMade(); }
    };
    await ownMemory();
    const models = await api('GET', `/v1/harnesses/${made.harness}/models`);
    const offered = (models.j?.models || []).find((m) => m.id === pair.model);
    if (!offered || offered.available === false) throw new Error(`${pair.model} is not one this instance can run on ${pair.base} (${offered ? 'not available' : 'not offered'})`);
    log(`setup made on ${pair.base} + ${pair.model}${made.memories.length ? ', with a memory' : ''}`);

    // 2. the request, through the console's own route, read frame by frame (lib/chat.ts streamResponse)
    const ranAt = Date.now();
    const got = await page.evaluate(async ([request, pair, hid, name]) => {
      const t0 = performance.now();
      const events = [];
      const r = await fetch('/api/harness/v1/responses', {
        method: 'POST', headers: { 'content-type': 'application/json' }, cache: 'no-store',
        body: JSON.stringify({ input: request, stream: true, store: true, model: pair.model, backend: pair.base,
          metadata: { harness_id: hid, harness_name: name, model: pair.model } }),
      });
      if (!r.ok || !r.body) return { status: r.status, error: (await r.text()).slice(0, 500), events };
      const rd = r.body.getReader(), dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf('\n\n')) >= 0) {
          const frame = buf.slice(0, k); buf = buf.slice(k + 2);
          const data = frame.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).replace(/^ /, '')).join('\n');
          if (!data || data === '[DONE]') continue;
          try { events.push({ t: Math.round(performance.now() - t0), ev: JSON.parse(data) }); } catch { /* a malformed frame */ }
        }
      }
      return { status: r.status, events };
    }, [request, pair, made.harness, tpl0.name]);
    if (got.error) throw new Error(`the request was refused: ${got.status} ${got.error}`);
    const created = got.events.find((e) => e.ev.type === 'response.created');
    made.session = created?.ev?.response?.metadata?.session_id || ''; keepMade();
    await ownMemory();
    const end = got.events.find((e) => /^response\.(completed|failed|incomplete)$/.test(e.ev.type));
    if (!end) throw new Error(`the stream ended with no terminal event (${got.events.length} events)`);
    log(`${got.events.length} events, ${end.ev.type} after ${end.t} ms, served by ${end.ev.response?.served_model || '?'}`);

    // the events are kept before any file is read, so a file that cannot be read never loses the run
    fs.writeFileSync(path.join(rawDir, 'events.json'), JSON.stringify({ demo, ranAt, pair, request, events: got.events }), { mode: 0o600 });

    // 3. the files the answer cites, through the console's own route (lib/chat.ts containerFileUrl): the citation's
    //    own download_url is the gateway's address, which the console's pages do not serve
    const cites = [];
    for (const e of got.events) {
      const a = e.ev.type === 'response.output_text.annotation.added' ? e.ev.annotation : null;
      if (a && a.type === 'container_file_citation' && !cites.some((x) => x.file_id === a.file_id)) cites.push(a);
    }
    const files = [];
    for (const a of cites) {
      const f = await page.evaluate(async (u) => {
        const r = await fetch(u, { cache: 'no-store' });
        if (!r.ok) return { status: r.status };
        const buf = new Uint8Array(await r.arrayBuffer());
        let s = ''; for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000));
        return { status: r.status, mime: r.headers.get('content-type') || '', b64: btoa(s) };
      }, `/api/harness/v1/containers/${encodeURIComponent(a.container_id)}/files/${encodeURIComponent(a.file_id)}/content`);
      if (f.status !== 200) throw new Error(`a cited file could not be read: ${a.filename} (${f.status})`);
      const raw = path.join(rawDir, 'files', String(files.length + 1));
      fs.mkdirSync(path.dirname(raw), { recursive: true, mode: 0o700 });
      fs.writeFileSync(raw, Buffer.from(f.b64, 'base64'), { mode: 0o600 });
      files.push({ file_id: a.file_id, container_id: a.container_id, filename: a.filename, download_url: a.download_url, mime: f.mime.split(';')[0], raw });
    }
    const capture = { demo, ranAt, pair, request, template: { ...tpl0, base: pair.base, model: pair.model, plugins: [] }, events: got.events, files };
    fs.writeFileSync(path.join(rawDir, 'raw.json'), JSON.stringify(capture), { mode: 0o600 });
    log(`${files.length} files kept in the raw capture`);
    return capture;
  } finally {
    await cleanup(made, b).catch((e) => log('cleanup did not finish:', e.message, `(run --cleanup ${madePath})`));
    await b.close();
  }
}

/** Deletes exactly what made.json names: the task, the setup, its memory. */
async function cleanup(made, browser) {
  const PW = process.env.PW;
  const b = browser || await (await import(PW ? path.join(PW, 'index.mjs') : 'playwright')).chromium.launch();
  try {
    const page = await (await b.newContext()).newPage();
    await page.goto(`${made.base}/login`);
    await page.waitForTimeout(800);
    if (page.url().includes('/login')) {
      await page.fill('#sh-user', process.env.HR_USER); await page.fill('#sh-pass', process.env.HR_PASS);
      await page.click('button[type="submit"]'); await page.waitForURL((u) => !u.toString().includes('/login'), { timeout: 60000 });
    }
    const del = (p) => page.evaluate(async (p) => (await fetch('/api/harness' + p, { method: 'DELETE', cache: 'no-store' })).status, p);
    if (made.session) log(`deleted session ${made.session}: ${await del('/v1/sessions/' + encodeURIComponent(made.session))}`);
    if (made.harness) log(`deleted harness ${made.harness}: ${await del('/v1/harnesses/' + encodeURIComponent(made.harness))}`);
    for (const m of made.memories || (made.memory ? [made.memory] : [])) log(`deleted memory ${m}: ${await del('/v1/memories/' + encodeURIComponent(m))}`);
  } finally { if (!browser) await b.close(); }
}

// ── the run, derived ────────────────────────────────────────────────────────────────────────────────────────────────
function derive(cap) {
  const demo = cap.demo;
  const slug = slugOf(cap.template.name);
  const dir = `/demos/${slug}/${cap.ranAt}`;
  // the run's own ids, by kind, in the order they appear
  const ids = new Map();
  const count = {};
  const idOf = (v) => {
    if (ids.has(v)) return ids.get(v);
    const m = /^([a-z]+)_/.exec(v);
    const kind = m ? m[1] : 'id';
    count[kind] = (count[kind] || 0) + 1;
    const n = kind === 'resp' ? `resp_recorded_${demo}` : `${kind}_recorded_${count[kind]}`;
    ids.set(v, n);
    return n;
  };
  const session = cap.events.find((e) => e.ev.type === 'response.created')?.ev?.response?.metadata?.session_id || '';
  // the files: kept under their own names, each the run's citation of it
  const kept = cap.files.map((f, i) => {
    const name = path.basename(f.filename);
    const bytes = fs.statSync(f.raw).size;
    return { ...f, n: i + 1, src: `${dir}/${name}`, bytes };
  });
  const fileBy = new Map(kept.map((f) => [f.file_id, f]));
  // the sandbox's own paths: the task's folder reads relative, the agent's home as ~
  const homes = new Set(), folders = new Set();
  const text = JSON.stringify(cap.events);
  for (const m of text.matchAll(/(\/[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*\/\.hermes)\b/g)) homes.add(m[1].replace(/\/\.hermes$/, ''));
  if (session) for (const m of text.matchAll(new RegExp(`(/[A-Za-z0-9_./-]*${session.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'g'))) folders.add(m[1]);
  const scrub = (s) => {
    let out = s;
    // the home first: it lies inside the task's folder, and read relative it would lose its ~
    for (const h of [...homes].sort((a, b) => b.length - a.length)) out = out.split(h + '/').join('~/').split(h).join('~');
    for (const f of [...folders].sort((a, b) => b.length - a.length)) out = out.split(f + '/').join('').split(f).join('.');
    if (session) out = out.split(session).join('recorded');
    return out;
  };
  const DROP = new Set(['trace', 'trace_id', 'cost', 'costs', 'cost_usd', 'receipts', 'billing']);
  const walk = (v, key) => {
    if (Array.isArray(v)) return v.map((x) => walk(x));
    if (v && typeof v === 'object') {
      const o = {};
      for (const [k, x] of Object.entries(v)) {
        if (DROP.has(k)) continue;
        if (k === 'metadata' && x && typeof x === 'object') { o[k] = x.session_id ? { session_id: 'recorded' } : {}; continue; }
        o[k] = walk(x, k);
      }
      if (o.type === 'container_file_citation' && fileBy.has(v.file_id)) {
        const f = fileBy.get(v.file_id);
        o.container_id = 'recorded'; o.file_id = `recorded-file-${f.n}`; o.download_url = f.src;
      }
      return o;
    }
    if (typeof v === 'string') {
      if ((key === 'id' || key === 'call_id' || key === 'item_id') && /^[a-z]+_[A-Za-z0-9_-]+$/.test(v)) return idOf(v);
      if (key === 'container_id') return 'recorded';
      return scrub(v);
    }
    return v;
  };
  const events = cap.events.map((e) => ({ t: e.t, ev: walk(e.ev) }));
  const end = events.find((e) => /^response\.(completed|failed|incomplete)$/.test(e.ev.type));
  const run = {
    demo, ranAt: cap.ranAt, base: cap.pair.base, model: cap.pair.model, request: cap.request,
    durMs: end.t, status: end.ev.response?.status || '',
    template: cap.template,
    files: kept.map((f) => ({ name: f.filename, mime: f.mime, bytes: f.bytes, src: f.src })),
    events,
  };
  return { run, kept };
}

function write(run, kept) {
  for (const f of kept) {
    const to = path.join(PUBLIC, f.src);
    fs.mkdirSync(path.dirname(to), { recursive: true });
    fs.copyFileSync(f.raw, to);
    fs.chmodSync(to, 0o644);   // served to every visitor; the raw copy is the recorder's alone
  }
  let text = fs.readFileSync(REC_TS, 'utf8');
  const ind = (s) => s.split('\n').join('\n  ');
  const block = [
    '{',
    `  demo: ${run.demo},`,
    `  ranAt: ${run.ranAt},`,
    `  base: ${JSON.stringify(run.base)},`,
    `  model: ${JSON.stringify(run.model)},`,
    `  request: ${JSON.stringify(run.request)},`,
    `  durMs: ${run.durMs},`,
    `  status: ${JSON.stringify(run.status)},`,
    `  template: ${ind(JSON.stringify(run.template, null, 2))},`,
    `  files: ${ind(JSON.stringify(run.files, null, 2))},`,
    '  events: [',
    ...run.events.map((e) => `    ${JSON.stringify(e)},`),
    '  ],',
    '},',
  ].join('\n');
  // the new run after every run already there, which stay byte for byte
  if (!text.endsWith('\n];\n')) throw new Error('recorded.ts does not end with RECORDED\'s close');
  text = text.slice(0, -'];\n'.length) + block + '\n];\n';
  // DEMO_TEMPLATES[demo]: the setup the demo is now saved as, which this run ran on
  const t = demoTemplates(text);
  const list = t.list.map((x) => (x.demo === run.demo ? run.template : x));
  text = text.slice(0, t.start) + JSON.stringify(list, null, 2) + text.slice(t.end);
  fs.writeFileSync(REC_TS, text);
}

// ── main ────────────────────────────────────────────────────────────────────────────────────────────────────────────
if (args[0] === '--cleanup') {
  await cleanup(JSON.parse(fs.readFileSync(args[1], 'utf8')));
} else {
  let cap;
  if (args[0] === '--derive') cap = JSON.parse(fs.readFileSync(path.join(args[1], 'raw.json'), 'utf8'));
  else {
    const demo = Number(args[0]);
    if (!Number.isInteger(demo) || demo < 0) throw new Error('usage: node scripts/record-demo.mjs <demo index> | --derive <raw dir> | --cleanup <made.json>');
    const rawDir = process.env.RAW || fs.mkdtempSync(path.join(os.tmpdir(), 'record-demo-'));
    fs.mkdirSync(rawDir, { recursive: true, mode: 0o700 });
    log(`raw capture in ${rawDir}`);
    cap = await record(demo, rawDir);
    if (args.includes('--record-only')) { log(`recorded; derive it with --derive ${rawDir}`); process.exit(0); }
  }
  const { run, kept } = derive(cap);
  write(run, kept);
  log(`demo ${run.demo} recorded again: ranAt ${run.ranAt}, ${run.base} + ${run.model}, ${run.status} in ${run.durMs} ms, ${run.events.length} events, ${run.files.length} files`);
}
