/** @jest-environment node */
// Placing a call through the console: an app with an API key gets a whole connect address, and the console's own page keeps the path.
jest.mock('undici', () => ({ Agent: class { constructor() { /* no connection pool in a test */ } } }));
jest.mock('@/lib/edition', () => ({ LOCAL_MEMBER: 'owner', LOCAL_ORG: 'local', SELF_HOSTED: true }));
jest.mock('@/lib/selfhost-auth', () => ({ AUTH_DISABLED: false, SESSION_COOKIE: 'hr_session' }));
jest.mock('@/lib/selfhost-session', () => ({ signedIn: async (c?: string) => (c === 'signed-in' ? 'yes' : 'no'), untilSignOut: (b: unknown) => b }));

import { POST } from './proxy';

const PATH = '/v1/realtime/connect';
const BODY = JSON.stringify({ call_id: 'hrrt_1', connect: { transport: 'websocket', url: PATH, token: 't' }, connect_url: PATH });
let status = 201;
beforeEach(() => {
  status = 201;
  global.fetch = jest.fn(async () => new Response(BODY, { status, headers: { 'content-type': 'application/json', 'content-length': String(BODY.length), 'uhp-version': '1' } })) as unknown as typeof fetch;
});
const call = (path: string[], headers: Record<string, string> = {}, session?: string) => POST({
  headers: new Headers({ host: 'c.example', 'x-forwarded-proto': 'https', authorization: 'Bearer k', ...headers }),
  cookies: { get: () => (session ? { value: session } : undefined) }, nextUrl: { search: '', protocol: 'http:' }, method: 'POST', body: null, arrayBuffer: async () => new ArrayBuffer(0),
} as never, { params: Promise.resolve({ path }) });
const PLACE = ['v1', 'harnesses', 'chrn_1', 'realtime', 'sessions'];

test('an app with a key gets an address it can open, and an answer whose length fits it', async () => {
  const r = await call(PLACE), text = await r.text();
  expect(r.status).toBe(201);
  expect(JSON.parse(text).connect.url).toBe('wss://c.example/api/harness/v1/realtime/connect');
  expect([null, String(text.length)]).toContain(r.headers.get('content-length'));
  expect(r.headers.get('uhp-version')).toBe('1');
});

test('a refused call and any other route pass as they came', async () => {
  expect(await (await call(['v1', 'harnesses'])).text()).toBe(BODY);
  status = 409;
  expect(await (await call(PLACE)).text()).toBe(BODY);
});

test('the signed-in page gets the answer byte for byte, whatever address the API is set to', async () => {
  for (const headers of [{}, { authorization: '' }] as Record<string, string>[]) {
    expect(await (await call(PLACE, headers, 'signed-in')).text()).toBe(BODY);
  }
  process.env.HARNESS_PUBLIC_BASE_URL = 'https://other.example/api/harness';
  try {
    expect(await (await call(PLACE, {}, 'signed-in')).text()).toBe(BODY);
    expect((await (await call(PLACE)).json()).connect.url).toBe('wss://other.example/api/harness/v1/realtime/connect');
  } finally { delete process.env.HARNESS_PUBLIC_BASE_URL; }
});
