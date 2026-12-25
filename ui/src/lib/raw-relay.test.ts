/** @jest-environment node */
// The relay on a real server and real sockets: a body goes on whole and no faster than it is taken, a refused one is
// never kept, and an answer comes as it is made.
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import type { NextRequest } from 'next/server';
import { answer, requestOf } from './raw-relay';

const MB = 1 << 20;
const until = async (ok: () => boolean) => { for (let i = 0; i < 200 && !ok(); i++) await new Promise((r) => setTimeout(r, 10)); return ok(); };
let server: http.Server;
const failed: unknown[] = [];
const serve = async (run: (r: NextRequest) => Promise<Response>) => {
  server = http.createServer((q, s) => { run(requestOf(q, s)).then((r) => answer(q, s, r)).catch((e) => { failed.push(e); s.destroy(); }); });
  await new Promise<void>((r) => { server.listen(0, '127.0.0.1', r); });
};
const ask = (method: string, headers: Record<string, string> = {}) =>
  http.request({ host: '127.0.0.1', port: (server.address() as AddressInfo).port, path: '/api/harness/v1/x?a=1', method, headers, agent: false });
const answered = (q: http.ClientRequest) => new Promise<{ status: number; body: string; headers: http.IncomingHttpHeaders }>((ok, no) => {
  q.on('error', no);
  q.on('response', (r) => { let b = ''; r.on('data', (d) => { b += d; }); r.on('end', () => ok({ status: r.statusCode!, body: b, headers: r.headers })); r.on('error', no); });
});
/** Writes `n` MB as fast as the other side takes them; what is not taken stays counted. */
const pour = (q: http.ClientRequest, n: number) => {
  const sent = { mb: 0 };
  const go = () => { while (sent.mb < n) { sent.mb += 1; if (!q.write(Buffer.alloc(MB, 7))) { q.once('drain', go); return; } } q.end(); };
  go();
  return sent;
};
afterEach(() => { server.closeAllConnections(); server.close(); failed.length = 0; });

test.each([['GET', true], ['POST', false]])('%s: a reader who leaves before the answer begins ends the wait: %s', async (method, ends) => {
  let signal: AbortSignal | undefined;
  await serve((r) => { signal = r.signal; return new Promise(() => {}); });
  const q = ask(method); q.on('error', () => {}); q.end();
  expect(await until(() => !!signal)).toBe(true);
  expect(signal!.aborted).toBe(false);
  q.destroy();
  if (ends) expect(await until(() => signal!.aborted)).toBe(true);
  else { await new Promise((r) => setTimeout(r, 100)); expect(signal!.aborted).toBe(false); }     // what was sent is done, seen or not
});

test('a body goes on whole, with its method, address and headers', async () => {
  let bytes = 0; let seen: unknown[] = [];
  await serve(async (r) => {
    seen = [r.method, r.nextUrl.pathname, r.nextUrl.search, r.headers.get('x-one')];
    for await (const c of r.body as unknown as AsyncIterable<Uint8Array>) { bytes += c.byteLength; if (c.some((x) => x !== 7)) throw new Error('other bytes'); }
    return Response.json({ ok: 1 });
  });
  const q = ask('PUT', { 'x-one': 'a' });
  const got = answered(q);
  pour(q, 11);
  expect((await got).status).toBe(200);
  expect(bytes).toBe(11 * MB);
  expect(seen).toEqual(['PUT', '/api/harness/v1/x', '?a=1', 'a']);
});

test('a reader that waits makes the sender wait', async () => {
  let go = () => {};
  const held = new Promise<void>((r) => { go = r; });
  let bytes = 0;
  await serve(async (r) => {
    const reader = r.body!.getReader();
    bytes += (await reader.read()).value!.byteLength;
    await held;
    for (;;) { const { done, value } = await reader.read(); if (done) break; bytes += value.byteLength; }
    return new Response('done');
  });
  const q = ask('POST');
  const got = answered(q);
  const sent = pour(q, 64);
  await until(() => bytes > 0);
  await new Promise((r) => setTimeout(r, 300));
  expect(sent.mb).toBeLessThan(32);            // what sockets hold, not the whole
  go();
  expect((await got).body).toBe('done');
  expect(bytes).toBe(64 * MB);
});

test('a refusal that never looks at the body reaches a sender who is not finished', async () => {
  await serve(async () => Response.json({ detail: 'no' }, { status: 401 }));
  const q = ask('POST', { 'content-length': String(64 * MB), connection: 'close' });
  const got = answered(q);
  pour(q, 64);
  expect(await got.catch((e) => ({ status: 0, body: String(e.code) }))).toMatchObject({ status: 401, body: '{"detail":"no"}' });
});

test('so does one from a reader that has had enough', async () => {
  await serve(async (r) => { const reader = r.body!.getReader(); await reader.read(); await reader.cancel(); return new Response('too large', { status: 413 }); });
  const q = ask('POST', { 'content-length': String(64 * MB), connection: 'close' });
  const got = answered(q);
  pour(q, 64);
  expect(await got.catch((e) => ({ status: 0, body: String(e.code) }))).toMatchObject({ status: 413, body: 'too large' });
});

test('a sender who goes away midway is an error, not an end', async () => {
  let end = '';
  await serve(async (r) => {
    const reader = r.body!.getReader();
    try { for (;;) if ((await reader.read()).done) { end = 'whole'; break; } } catch (e) { end = (e as Error).message; }
    return new Response();
  });
  const q = ask('POST', { 'content-length': String(4 * MB) });
  q.on('error', () => {});
  q.write(Buffer.alloc(MB), () => setTimeout(() => q.destroy(), 50));
  await until(() => end !== '');
  expect(end).toBe('the sender went away before the end');
});

test('an answer comes as it is made, and its source ends when the reader leaves', async () => {
  const cancelled = jest.fn();
  let out!: ReadableStreamDefaultController<Uint8Array>;
  await serve(async () => new Response(new ReadableStream<Uint8Array>({ start(c) { out = c; }, cancel: cancelled }), { headers: { 'content-type': 'text/event-stream' } }));
  const q = ask('GET');
  q.on('error', () => {});
  let text = '';
  q.on('response', (r) => { r.on('data', (d) => { text += d; }); r.on('error', () => {}); });
  q.end();
  await until(() => !!out);
  out.enqueue(new TextEncoder().encode('data: 1\n\n'));
  expect(await until(() => text === 'data: 1\n\n')).toBe(true);
  expect(cancelled).not.toHaveBeenCalled();
  q.destroy();
  expect(await until(() => cancelled.mock.calls.length > 0)).toBe(true);
});

test('an answer that breaks off is not one that ended', async () => {
  let n = 0;
  await serve(async () => new Response(new ReadableStream<Uint8Array>({ pull(c) { n += 1; if (n === 1) c.enqueue(new Uint8Array(10)); else c.error(new Error('gone')); } })));
  const q = ask('GET');
  const got = answered(q);
  q.end();
  await expect(got).rejects.toThrow();
});

test('a slow reader makes the source wait', async () => {
  let made = 0;
  await serve(async () => new Response(new ReadableStream<Uint8Array>({ pull(c) { made += 1; if (made > 64) c.close(); else c.enqueue(new Uint8Array(MB)); } }, { highWaterMark: 0 })));
  const q = ask('GET');
  const r = await new Promise<http.IncomingMessage>((ok) => { q.on('response', ok); q.end(); });
  r.pause();
  await new Promise((x) => setTimeout(x, 300));
  expect(made).toBeLessThan(32);
  let bytes = 0;
  r.on('data', (d) => { bytes += d.length; });
  r.resume();
  await new Promise((x) => { r.on('end', x); });
  expect(bytes).toBe(64 * MB);
});

test('status, headers and more than one cookie', async () => {
  await serve(async () => { const r = new Response(null, { status: 204, headers: { allow: 'GET' } }); r.headers.append('set-cookie', 'a=1'); r.headers.append('set-cookie', 'b=2'); return r; });
  const q = ask('OPTIONS');
  const got = answered(q);
  q.end();
  expect(await got).toMatchObject({ status: 204, body: '', headers: { allow: 'GET', 'set-cookie': ['a=1', 'b=2'] } });
});
