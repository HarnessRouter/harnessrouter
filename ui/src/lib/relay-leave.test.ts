/** @jest-environment node */
// What comes back through the relay. A page that is closed ends its stream at the gateway too: through Next's own fetch, which would keep a second branch
// of a GET's answer and read on for it.
import { createDedupeFetch } from 'next/dist/server/lib/dedupe-fetch';
import { NextRequest } from 'next/server';

const env = { ...process.env };
const real = global.fetch;
afterEach(() => { process.env = env; global.fetch = real; });

test.each(['GET', 'POST'] as const)('%s: a reader who leaves ends the source', async (method) => {
  jest.resetModules();
  process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '1', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  const relay = await import('@/app/api/harness/[...path]/proxy');
  const left = jest.fn();
  const source = () => new Response(new ReadableStream({ pull(c) { c.enqueue(new Uint8Array([1])); }, cancel: left }), { headers: { 'content-type': 'text/event-stream' } });
  global.fetch = createDedupeFetch((async () => source()) as unknown as typeof fetch) as typeof fetch;
  const res = await relay[method](new NextRequest('http://localhost/api/harness/v1/x', { method, headers: { host: 'localhost' } }), { params: Promise.resolve({ path: ['v1', 'x'] }) });
  const reader = res.body!.getReader();
  await reader.read();
  void reader.cancel();                  // two branches of one stream: this would never settle
  await new Promise((r) => { setTimeout(r, 20); });
  expect(left).toHaveBeenCalledTimes(1);
});

test('a wait the reader ended is passed on, and is not said to be the service\'s fault', async () => {
  jest.resetModules();
  process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '1', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  const relay = await import('@/app/api/harness/[...path]/proxy');
  const said = jest.spyOn(console, 'error').mockImplementation(() => {});
  global.fetch = ((_u: string, i: RequestInit) => new Promise((_ok, no) => { i.signal?.addEventListener('abort', () => no(new DOMException('left', 'AbortError'))); setTimeout(() => no(new Error('nobody ended the wait')), 200); })) as typeof fetch;
  const reader = new AbortController();
  const res = relay.GET(new NextRequest('http://localhost/api/harness/v1/x', { signal: reader.signal, headers: { host: 'localhost' } }), { params: Promise.resolve({ path: ['v1', 'x'] }) });
  setTimeout(() => reader.abort(), 20);
  expect((await res).status).toBe(499);
  expect(said).not.toHaveBeenCalled();
  said.mockRestore();
});

test.each([[{}, '3'], [{ 'content-encoding': 'gzip' }, null]])('the length goes with the bytes it counts: %j', async (packed, length) => {
  jest.resetModules();
  process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '1', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  const relay = await import('@/app/api/harness/[...path]/proxy');
  global.fetch = (async () => new Response('abc', { headers: { 'content-length': '3', ...packed } })) as typeof fetch;
  const res = await relay.GET(new NextRequest('http://localhost/api/harness/v1/x', { headers: { host: 'localhost' } }), { params: Promise.resolve({ path: ['v1', 'x'] }) });
  expect(res.headers.get('content-length')).toBe(length);
});
