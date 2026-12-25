/** @jest-environment node */
// A page that is closed ends its stream at the gateway too: through Next's own fetch, which would keep a second branch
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
  const res = await relay[method](new NextRequest('http://localhost/api/harness/v1/x', { method }), { params: Promise.resolve({ path: ['v1', 'x'] }) });
  const reader = res.body!.getReader();
  await reader.read();
  void reader.cancel();                  // two branches of one stream: this would never settle
  await new Promise((r) => { setTimeout(r, 20); });
  expect(left).toHaveBeenCalledTimes(1);
});
