// Whether a self-hosted sign-in cookie is signed in, now. Every place that checks the cookie asks `signedIn` here (the
// middleware through selfhost-gate.ts; selfhost-session.places.test.ts lists them all), so a session that was signed
// out is out everywhere at once.
//
// The cookie is signed, not stored, so signing out has to be written down: a list, on the data volume beside the
// credentials, of the SHA-256 of each cookie that was signed out, until that cookie would have run out anyway. A hash,
// so the file signs nobody in, and so that a cookie from before the list existed can be signed out too.
//
// The file is the only truth, and each check reads it: it holds the last week's sign-outs and nothing else.
import { createHash, randomBytes } from 'node:crypto';
import { closeSync, fsyncSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { cookieExpiry, type SignedIn } from './selfhost-auth';
import { CREDENTIAL_STORE } from './selfhost-credentials';

export const SIGNED_OUT_STORE = join(dirname(CREDENTIAL_STORE), 'selfhost-signed-out.json');

const hashOf = (token: string) => createHash('sha256').update(token).digest('hex');

/** Hash to the time its cookie runs out. No file is an empty list; anything else that can't be read throws. */
function readList(): Map<string, number> {
  let raw: string;
  try {
    raw = readFileSync(SIGNED_OUT_STORE, 'utf8');
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === 'ENOENT') return new Map();
    throw e;
  }
  const ended = (JSON.parse(raw) as { ended?: unknown } | null)?.ended;
  if (!ended || typeof ended !== 'object' || Array.isArray(ended)) throw new Error('not a list');
  const list = new Map(Object.entries(ended as Record<string, number>));
  for (const [hash, until] of list) if (!/^[0-9a-f]{64}$/.test(hash) || !Number.isFinite(until)) throw new Error('not a list');
  return list;
}

/** Whole or not at all: written beside, flushed, then put in place. */
function writeList(list: Map<string, number>): void {
  const dir = dirname(SIGNED_OUT_STORE);
  mkdirSync(dir, { recursive: true });
  const tmp = `${SIGNED_OUT_STORE}.${randomBytes(6).toString('hex')}`;
  try {
    const f = openSync(tmp, 'wx', 0o600);
    try { writeFileSync(f, JSON.stringify({ ended: Object.fromEntries(list) })); fsyncSync(f); } finally { closeSync(f); }
    renameSync(tmp, SIGNED_OUT_STORE);
  } catch (e) {
    rmSync(tmp, { force: true });
    throw e;
  }
  const d = openSync(dir, 'r');
  try { fsyncSync(d); } finally { closeSync(d); }
}

let saidAt = 0;
function say(what: string, e: unknown): void {
  if (Date.now() - saidAt < 60_000) return;
  saidAt = Date.now();
  console.error(`[console] the list of signed-out sessions could not be ${what} (${SIGNED_OUT_STORE}): ${(e as NodeJS.ErrnoException)?.code || 'not a list'}`);
}

export async function signedIn(token: string | undefined): Promise<SignedIn> {
  if (!token || !(await cookieExpiry(token))) return 'no';
  try {
    return readList().has(hashOf(token)) ? 'no' : 'yes';
  } catch (e) {
    say('read', e);
    return 'unknown';
  }
}

/** End this cookie's session on the server, and its open streams. Throws when that could not be written down. */
export async function endSession(token: string | undefined): Promise<void> {
  const until = token ? await cookieExpiry(token) : 0;
  if (!token || !until) return;            // not a session: nothing to end
  const hash = hashOf(token);
  try {
    const now = Date.now();
    const list = new Map([...readList()].filter(([, t]) => t > now));
    list.set(hash, until);
    writeList(list);
  } catch (e) {
    say('written', e);
    throw e;
  }
  const streams = [...(open().get(hash) || [])];
  open().delete(hash);
  for (const close of streams) close();
}

/** Drop what has run out by itself. Asked at each sign-in; a sign-out does it too. A failure changes nothing. */
export function dropExpired(): void {
  try {
    const list = readList();
    const left = new Map([...list].filter(([, t]) => t > Date.now()));
    if (left.size < list.size) writeList(left);
  } catch (e) { say('written', e); }
}

// The streams open on each session, by its hash. On globalThis because each route is a bundle of its own.
const OPEN = Symbol.for('harnessrouter.selfhost.open-streams');
type Open = Map<string, Set<() => void>>;
const open = (): Open => ((globalThis as unknown as Record<symbol, Open>)[OPEN] ??= new Map());

/** Call `close` when this cookie's session is signed out, or at once if it has been since it was checked. Returns
 *  what to call when the stream has ended by itself. */
export function onSignOut(token: string, close: () => void): () => void {
  const hash = hashOf(token);
  const all = open();
  const mine = all.get(hash) || new Set();
  all.set(hash, mine.add(close));
  let out = true;
  try { out = readList().has(hash); } catch (e) { say('read', e); }
  const off = () => { mine.delete(close); if (!mine.size && all.get(hash) === mine) all.delete(hash); };
  if (out) { off(); close(); }
  return off;
}

/** A stream that ends when this cookie's session is signed out. */
export function untilSignOut(body: ReadableStream<Uint8Array>, token: string): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  let off = () => {};
  let ended = false;
  return new ReadableStream<Uint8Array>({
    start(out) {
      off = onSignOut(token, () => {
        if (ended) return;
        ended = true;
        out.close();
        void reader.cancel().catch(() => {});
      });
    },
    async pull(out) {
      try {
        const { done, value } = await reader.read();
        if (ended) return;
        if (!done) { out.enqueue(value); return; }
        ended = true; off(); out.close();
      } catch (e) {
        if (ended) return;
        ended = true; off(); out.error(e);
      }
    },
    cancel(why) { ended = true; off(); return reader.cancel(why); },
  }, { highWaterMark: 0 });
}
