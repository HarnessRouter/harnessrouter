/** @jest-environment node */
// A chat app's webhook through this proxy (the sign-in gate lets /api/harness/v1/tag/hooks/ through without a
// session, middleware.hooks.test.ts). The gateway checks Slack's and Meta's signatures over the RAW body and
// Telegram's secret token header, so the proxy must hand on the body byte for byte (no JSON re-encoding, no
// charset change), the headers each platform signs with, and a GET's query (WhatsApp's hub.challenge); and, the
// caller having no session, it must add no trust of its own.
jest.mock('undici', () => ({ Agent: class { constructor() { /* no connection pool in a test */ } } }));
jest.mock('@/lib/edition', () => ({ LOCAL_MEMBER: 'owner', LOCAL_ORG: 'local', SELF_HOSTED: true }));
jest.mock('@/lib/selfhost-auth', () => ({ AUTH_DISABLED: false, SESSION_COOKIE: 'hr_selfhost' }));
jest.mock('@/lib/selfhost-session', () => ({ signedIn: async () => 'no', untilSignOut: (b: unknown) => b }));

import { NextRequest } from 'next/server';

process.env.HARNESS_INTERNAL_KEY = 'internal-test-key';
process.env.HARNESS_GATEWAY_URL = 'http://gateway.test:8080';
// eslint-disable-next-line @typescript-eslint/no-require-imports -- read after the environment above is set
const { GET, POST } = require('./proxy') as typeof import('./proxy');

type Sent = { url: string; method: string; headers: Record<string, string>; body: Uint8Array | null };
let sent: Sent[] = [];

async function bytesOf(body: unknown): Promise<Uint8Array | null> {
  if (body == null) return null;
  if (body instanceof ArrayBuffer) return new Uint8Array(body);
  if (body instanceof Uint8Array) return body;
  return new Uint8Array(await new Response(body as ReadableStream).arrayBuffer());
}

beforeEach(() => {
  sent = [];
  global.fetch = jest.fn(async (url: string, init: { method: string; headers: Record<string, string>; body?: unknown }) => {
    sent.push({ url: String(url), method: init.method, headers: init.headers, body: await bytesOf(init.body) });
    return new Response('ok', { status: 200, headers: { 'content-type': 'text/plain' } });
  }) as unknown as typeof fetch;
});

const ctx = (path: string) => ({ params: Promise.resolve({ path: path.split('/').filter(Boolean).map((s) => decodeURIComponent(s)) }) });
function hook(method: 'GET' | 'POST', path: string, headers: Record<string, string>, body?: Uint8Array) {
  const req = new NextRequest(`http://box.example.test/api/harness/${path}`, { method, headers, body, duplex: 'half' } as ConstructorParameters<typeof NextRequest>[1]);
  const handler = method === 'GET' ? GET : POST;
  // the route's path segments, as Next hands them (without the query)
  return handler(req, ctx(path.split('?')[0]));
}

const enc = (s: string) => new TextEncoder().encode(s);

test('Slack: the raw form body and its signature headers arrive byte for byte, with no trust added', async () => {
  // a form-encoded interactivity payload: re-encoding it would break Slack's signature
  const raw = enc('payload=%7B%22type%22%3A%22block_actions%22%2C%22user%22%3A%7B%22id%22%3A%22U0TEST%22%7D%7D&x=+a%20b');
  const headers = {
    'content-type': 'application/x-www-form-urlencoded',
    'x-slack-signature': `v0=${'ab'.repeat(32)}`,
    'x-slack-request-timestamp': '1790000000',
  };
  const res = await hook('POST', 'v1/tag/hooks/slack/tacc_2/interactivity', headers, raw);
  expect(res.status).toBe(200);
  expect(sent).toHaveLength(1);
  const s = sent[0];
  expect(s.url).toBe('http://gateway.test:8080/v1/tag/hooks/slack/tacc_2/interactivity');
  expect(s.method).toBe('POST');
  expect(Array.from(s.body!)).toEqual(Array.from(raw));
  expect(s.headers['content-type']).toBe('application/x-www-form-urlencoded');
  expect(s.headers['x-slack-signature']).toBe(headers['x-slack-signature']);
  expect(s.headers['x-slack-request-timestamp']).toBe('1790000000');
  // no session: no internal key and no pinned identity, so the gateway judges the request on its signature alone
  expect(s.headers['x-harness-internal']).toBeUndefined();
  expect(s.headers['x-harness-org']).toBeUndefined();
  expect(s.headers['x-harness-member']).toBeUndefined();
});

test('Slack events: a JSON body keeps its own spacing, key order and escapes', async () => {
  const raw = enc('{"token":"t","type":"event_callback",  "event":{"text":"caf\\u00e9 é <@U0TEST>","ts":"1790000000.000100"}}\n');
  await hook('POST', 'v1/tag/hooks/slack/tacc_2/events', { 'content-type': 'application/json', 'x-slack-signature': 'v0=00', 'x-slack-request-timestamp': '1' }, raw);
  expect(Array.from(sent[0].body!)).toEqual(Array.from(raw));
  expect(sent[0].headers['content-type']).toBe('application/json');
});

test('WhatsApp: Meta\'s signature over a body with non-ASCII and arbitrary bytes, byte for byte', async () => {
  const raw = new Uint8Array([...enc('{"entry":[{"changes":[{"value":{"messages":[{"text":{"body":"olá 👋"}}]}}]}]}'), 0xff, 0xfe, 0x00, 0x0a]);
  await hook('POST', 'v1/tag/hooks/whatsapp/tacc_3', {
    'content-type': 'application/json; charset=utf-8',
    'x-hub-signature-256': `sha256=${'cd'.repeat(32)}`,
  }, raw);
  expect(sent[0].url).toBe('http://gateway.test:8080/v1/tag/hooks/whatsapp/tacc_3');
  expect(Array.from(sent[0].body!)).toEqual(Array.from(raw));
  expect(sent[0].headers['content-type']).toBe('application/json; charset=utf-8');
  expect(sent[0].headers['x-hub-signature-256']).toBe(`sha256=${'cd'.repeat(32)}`);
  expect(sent[0].headers['x-harness-internal']).toBeUndefined();
});

test('WhatsApp\'s verification GET keeps its query, and its answer comes back as the gateway sent it', async () => {
  const q = 'hub.mode=subscribe&hub.challenge=1158201444&hub.verify_token=vt-abc_123';
  const res = await hook('GET', `v1/tag/hooks/whatsapp/tacc_3?${q}`, {});
  expect(sent[0].url).toBe(`http://gateway.test:8080/v1/tag/hooks/whatsapp/tacc_3?${q}`);
  expect(sent[0].method).toBe('GET');
  expect(sent[0].body).toBeNull();
  expect(await res.text()).toBe('ok');
  expect(res.headers.get('content-type')).toBe('text/plain');
});

test('Telegram: its secret token header arrives as sent', async () => {
  const raw = enc('{"update_id":10000,"message":{"message_id":1,"chat":{"id":-1001,"type":"group"},"text":"@test_bot hi"}}');
  await hook('POST', 'v1/tag/hooks/telegram/tacc_1', {
    'content-type': 'application/json', 'x-telegram-bot-api-secret-token': 'tg-secret_TEST-0123456789',
  }, raw);
  expect(sent[0].headers['x-telegram-bot-api-secret-token']).toBe('tg-secret_TEST-0123456789');
  expect(Array.from(sent[0].body!)).toEqual(Array.from(raw));
});

test('control-plane MCP forwards browser and protocol headers without adding a session header', async () => {
  global.fetch = jest.fn(async (url: string, init: { method: string; headers: Record<string, string>; body?: unknown }) => {
    sent.push({ url: String(url), method: init.method, headers: init.headers, body: await bytesOf(init.body) });
    return new Response('{"jsonrpc":"2.0","id":1,"result":{}}', {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  }) as unknown as typeof fetch;
  const raw = enc('{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}');
  const res = await hook('POST', 'v1/mcp', {
    'content-type': 'application/json', accept: 'application/json, text/event-stream',
    origin: 'http://box.example.test', authorization: 'Bearer public-test',
    'mcp-protocol-version': '2026-07-28', 'mcp-method': 'tools/list',
  }, raw);
  expect(res.status).toBe(200);
  expect(sent[0].headers.accept).toBe('application/json, text/event-stream');
  expect(sent[0].headers.origin).toBe('http://box.example.test');
  expect(sent[0].headers['mcp-protocol-version']).toBe('2026-07-28');
  expect(sent[0].headers['mcp-method']).toBe('tools/list');
  expect(await res.text()).toContain('"jsonrpc":"2.0"');
  expect(res.headers.get('mcp-session-id')).toBeNull();
});

test('a caller cannot hand itself the trust key through a hook', async () => {
  await hook('POST', 'v1/tag/hooks/telegram/tacc_1', { 'content-type': 'application/json', 'x-harness-internal': 'guess' }, enc('{}'));
  expect(sent[0].headers['x-harness-internal']).toBeUndefined();
});

test('a hook address that reads as another route is refused before the gateway', async () => {
  // the gate opens the prefix; a segment such as '..%2f..%2faccounts' is the proxy's to refuse (lib/relay-path)
  const res = await hook('POST', 'v1/tag/hooks/..%2F..%2Faccounts%2Ftacc_1%2Fpause', { 'content-type': 'application/json' }, enc('{}'));
  expect(res.status).toBe(404);
  expect(sent).toHaveLength(0);
});
