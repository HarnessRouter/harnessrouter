// A record's last edits leave the page: when it closes, when the tab goes, and after a 409 while the stream was down.
import * as Y from 'yjs';
import { Awareness, encodeAwarenessUpdate } from 'y-protocols/awareness';
import { LiveRecord } from './liveRecord';

const b64 = (u: Uint8Array) => Buffer.from(u).toString('base64');
const listeners = new Map<string, (e: MessageEvent) => void>();
let closed = false;
let stream: FakeEventSource;
class FakeEventSource {
  readyState = 1; onerror: (() => void) | null = null; onopen = null;
  constructor() { stream = this; }
  addEventListener(name: string, fn: (e: MessageEvent) => void) { listeners.set(name, fn); }
  close() { closed = true; }
}
const hello = () => {
  const doc = new Y.Doc();
  listeners.get('hello')!({ data: JSON.stringify({ epoch: 'e1', state: b64(Y.encodeStateAsUpdate(doc)), sv: b64(Y.encodeStateVector(doc)), awareness: b64(encodeAwarenessUpdate(new Awareness(doc), [])), version: 1, canWrite: true, gone: false }) } as MessageEvent);
};
let answer = 204;
let posted: string[];
/** What the server holds after each POST, applied in order as it would apply them. */
const texts = () => { const d = new Y.Doc(); return posted.map((p) => { Y.applyUpdate(d, Buffer.from(JSON.parse(p).u, 'base64')); return d.getText('t').toString(); }); };
const open = () => { const l = new LiveRecord('m1', 'r1', () => {}, () => '#000'); hello(); return l; };
const type = (l: LiveRecord, s: string) => l.doc.getText('t').insert(l.doc.getText('t').length, s);
// a browser's BeforeUnloadEvent takes a returnValue; Node's Event only reads one
const asks = () => {
  const e = new Event('beforeunload', { cancelable: true });
  Object.defineProperty(e, 'returnValue', { value: true, writable: true });
  window.dispatchEvent(e);
  return e.defaultPrevented;
};
const keepalives = () => (globalThis.fetch as jest.Mock).mock.calls.map((c) => Boolean(c[1].keepalive));
const paste = 'x'.repeat(70_000);              // past what a closing tab may send with keepalive (64 KiB in all)

beforeEach(() => {
  jest.useFakeTimers();
  listeners.clear(); closed = false; answer = 204; posted = [];
  Object.assign(globalThis, {
    EventSource: FakeEventSource, window: new EventTarget(),
    fetch: jest.fn(async (_u: string, init: RequestInit) => { if (init.body) posted.push(String(init.body)); return { ok: answer < 300, status: answer }; }),
  });
});
afterEach(() => { jest.useRealTimers(); });

test('closing sends what the server has not confirmed, in one keepalive POST, and closes the stream', async () => {
  const l = open();
  type(l, 'saved ');
  await jest.advanceTimersByTimeAsync(50);
  type(l, 'unsent');
  l.destroy();
  expect(texts()).toEqual(['saved ', 'saved unsent']);
  expect((globalThis.fetch as jest.Mock).mock.calls[1][1].keepalive).toBe(true);
  expect(closed).toBe(true);
});

test('an edit answered 409 while the stream was down is sent again when the record closes', async () => {
  const l = open();
  answer = 409;
  type(l, 'typed offline');
  await jest.advanceTimersByTimeAsync(50);
  l.destroy();
  expect(texts()).toEqual(['typed offline', 'typed offline']);
});

test('a tab that closes sends its last edit on pagehide, with no cleanup run', () => {
  const l = open();
  type(l, 'last words');
  window.dispatchEvent(new Event('pagehide'));
  expect(texts()).toEqual(['last words']);
  l.destroy();
  expect(posted).toHaveLength(1);                 // nothing twice
});

test('nothing is sent before the hello, or once everything is confirmed', async () => {
  const early = new LiveRecord('m1', 'r1', () => {}, () => '#000');
  type(early, 'before hello');
  early.destroy();
  const l = open();
  type(l, 'x');
  await jest.advanceTimersByTimeAsync(50);
  l.destroy();
  expect(texts()).toEqual(['x']);
});

test('the browser asks before leaving only while the server can’t take what was typed', async () => {
  const l = open();
  type(l, 'sent');
  await jest.advanceTimersByTimeAsync(50);
  expect(asks()).toBe(false);                    // confirmed
  type(l, ' typing');
  expect(asks()).toBe(false);                    // live: the send on close takes it
  stream.onerror!();                             // the stream drops
  expect(asks()).toBe(true);
  hello();                                       // back: what's missing is sent and confirmed
  await jest.advanceTimersByTimeAsync(50);
  expect(asks()).toBe(false);
  l.destroy();
});

test('only the closing send is keepalive, so a routine POST in flight can’t use up what it needs', async () => {
  const l = open();
  type(l, 'a');
  await jest.advanceTimersByTimeAsync(50);
  type(l, 'b');
  l.destroy();
  expect(keepalives()).toEqual([false, true]);
  expect(texts()).toEqual(['a', 'ab']);
});

test('a paste too big for a closing tab to send makes the browser ask, until the server has it', async () => {
  const l = open();
  type(l, paste);
  expect(asks()).toBe(true);                     // live and saving, but a closed tab would drop it
  await jest.advanceTimersByTimeAsync(50);
  expect(asks()).toBe(false);                    // confirmed
  l.destroy();
});

test('a closing send too big for keepalive goes without it, and the browser asks until it’s answered', async () => {
  const l = open();
  let answered = () => {};
  (globalThis.fetch as jest.Mock).mockImplementationOnce((_u: string, init: RequestInit) => {
    posted.push(String(init.body));
    return new Promise((go) => { answered = () => go({ ok: true, status: 204 }); });
  });
  type(l, paste);
  l.destroy();
  expect(keepalives()).toEqual([false]);
  expect(texts()).toEqual([paste]);
  expect(asks()).toBe(true);                     // on its way: closing the tab now would cut it off
  answered();
  await jest.advanceTimersByTimeAsync(0);
  expect(asks()).toBe(false);
});
