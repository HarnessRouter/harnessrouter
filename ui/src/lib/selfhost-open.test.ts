/** @jest-environment node */
import { NextRequest } from 'next/server';
import { consoleOpenTo } from './selfhost-open';

const env = process.env;
let warn: jest.SpyInstance;
beforeEach(() => {
  process.env = { ...env, NODE_ENV: 'production', HR_PEER_WORD: 'w0rd', HR_CONSOLE_HOSTS: 'console.example.com, second.example.com' };
  warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => { process.env = env; warn.mockRestore(); });

const ask = (h: Record<string, string>, method = 'GET') => consoleOpenTo({ method, headers: new Headers({ host: 'localhost:3000', 'x-hr-peer': 'w0rd:outside', ...h }) });

test('a person from outside passes at localhost, an IP address and a name the owner set', () => {
  for (const host of ['localhost:3000', 'my.localhost:3000', '127.0.0.1:3000', '192.168.1.20', '[::1]:3000', 'console.example.com', 'SECOND.example.com:8443']) {
    expect([host, ask({ host })]).toEqual([host, 'yes']);
  }
});

test('a task does not, nor a request whose place is not known or is claimed', () => {
  for (const peer of ['w0rd:inside', 'outside', 'guess:outside', '', 'w0rd:', 'w0rd:outside, w0rd:outside']) {
    expect([peer, ask({ 'x-hr-peer': peer })]).toEqual([peer, 'inside']);
  }
  delete process.env.HR_PEER_WORD;
  expect(ask({ 'x-hr-peer': 'undefined:outside' })).toBe('inside');
  expect(ask({ 'x-hr-peer': ':outside' })).toBe('inside');
});

test('another name is refused, and the log names the setting once', () => {
  for (const host of ['elsewhere.example', 'console.example.com.elsewhere.example', 'notlocalhost', '']) expect([host, ask({ host })]).toEqual([host, 'host']);
  ask({ host: 'elsewhere.example' });
  const lines = warn.mock.calls.map((c) => String(c[0])).filter((l) => l.includes('elsewhere.example:') && !l.includes('console.example'));
  expect(lines).toHaveLength(1);
  expect(lines[0]).toContain('HR_CONSOLE_HOSTS');
});

test('a change comes from this console, or from a program that is no browser', () => {
  expect(ask({ origin: 'http://localhost:3000' }, 'POST')).toBe('yes');
  expect(ask({ host: 'console.example.com', origin: 'https://console.example.com' }, 'DELETE')).toBe('yes');
  expect(ask({}, 'POST')).toBe('yes');
  for (const origin of ['http://elsewhere.example', 'null', 'http://localhost:4000', '']) {
    expect([origin, ask({ origin }, 'POST')]).toEqual([origin, 'origin']);
    expect([origin, ask({ origin, upgrade: 'websocket' })]).toEqual([origin, 'origin']);
  }
  expect(ask({ origin: 'http://elsewhere.example' })).toBe('yes');   // reading: the browser gives that page no answer
});

test('with sign-in off the gate itself asks: a task gets no page and no answer, an API key goes on to the gateway', async () => {
  process.env = { ...process.env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '1' };
  jest.resetModules();
  const { refusal } = await import('./selfhost-access');
  const never = async () => { throw new Error('nobody is asked about a session'); };
  const go = (path: string, h: Record<string, string>, method = 'GET') =>
    refusal(new NextRequest(`http://localhost:3000${path}`, { method, headers: { host: 'localhost:3000', ...h } }), never);
  const inside = { 'x-hr-peer': 'w0rd:inside' }, outside = { 'x-hr-peer': 'w0rd:outside' };
  for (const path of ['/', '/settings', '/api/harness/v1/harnesses', '/data/workspaces/s1/a.png', '/api/memlive/m/r']) {
    expect([path, (await go(path, inside))?.status]).toEqual([path, 403]);
    expect([path, await go(path, outside)]).toEqual([path, null]);
  }
  expect(await go('/api/harness/v1/harnesses', { ...inside, authorization: 'Bearer sk-hr-x' })).toBeNull();
  expect(await go('/login', inside)).toBeNull();
  // a page at a name nobody set is refused on reading too, and says which setting allows it
  const page = await go('/', { ...outside, host: 'elsewhere.example' });
  expect(page?.status).toBe(403);
  expect(page?.headers.get('content-type')).toContain('text/html');
  expect(await page?.text()).toContain('HR_CONSOLE_HOSTS');
  const call = await go('/api/harness/v1/harnesses', { ...outside, host: 'elsewhere.example' });
  expect([call?.status, (await call?.json()).detail]).toEqual([403, expect.stringContaining('HR_CONSOLE_HOSTS')]);
});

test('with sign-in off the relay attaches the instance\'s own key for a person, never for a task', async () => {
  process.env = { ...process.env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '1', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  jest.resetModules();
  const fetched = global.fetch;
  const sent: Record<string, string>[] = [];
  global.fetch = (async (_u: string, i: { headers: Record<string, string> }) => { sent.push(i.headers); return new Response('{}'); }) as unknown as typeof fetch;
  try {
    const relay = await import('@/app/api/harness/[...path]/proxy');
    const go = (h: Record<string, string>) => relay.GET(new NextRequest('http://localhost:3000/api/harness/v1/x',
      { headers: { host: 'localhost:3000', authorization: 'Bearer sk-hr-x', ...h } }), { params: Promise.resolve({ path: ['v1', 'x'] }) });
    await go({ 'x-hr-peer': 'w0rd:outside' });
    await go({ 'x-hr-peer': 'w0rd:inside' });
    await go({ 'x-hr-peer': 'outside', 'x-harness-internal': 'k', 'x-harness-org': 'local' });
    expect(sent.map((h) => h['x-harness-internal'])).toEqual(['k', undefined, undefined]);
    expect(sent.map((h) => h['x-hr-peer'])).toEqual([undefined, undefined, undefined]);
  } finally { global.fetch = fetched; }
});
