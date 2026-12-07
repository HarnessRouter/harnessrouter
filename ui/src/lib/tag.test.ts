/** @jest-environment node */
// The chat connections' calls go through this console's proxy to the gateway (/api/harness), as every other gateway
// call does: with the sign-in's bearer and the console's own headers, and the gateway's refusal in its own words.
jest.mock('@/lib/auth', () => ({ getSession: () => ({ token: 'session-test', orgId: 'local', member: { email: 'owner' } }), handleAuthExpired: jest.fn() }));
jest.mock('@/lib/workspace', () => ({ workspaceHeaders: () => ({ 'x-harness-workspace': 'default' }), appendWorkspaceQuery: () => {} }));

import {
  approveCode, connectTelegram, decidePeer, disconnect, getConnection, listConnections, pauseConnection, saveSlackCredentials,
  saveWhatsAppCredentials, startSlack, startWhatsApp, TagError,
} from './tag';

type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };
let calls: Call[] = [];
let answer: { status: number; body: unknown } = { status: 200, body: {} };
beforeEach(() => {
  calls = [];
  answer = { status: 200, body: { accounts: [] } };
  global.fetch = jest.fn(async (url: string, init: RequestInit) => {
    calls.push({ url: String(url), method: String(init.method), headers: init.headers as Record<string, string>, body: init.body ? JSON.parse(String(init.body)) : undefined });
    return new Response(JSON.stringify(answer.body), { status: answer.status, headers: { 'content-type': 'application/json' } });
  }) as unknown as typeof fetch;
});

test('every call goes to /api/harness/v1/tag/…, with the bearer and the console\'s headers', async () => {
  answer.body = { accounts: [] };
  await listConnections('chrn_1');
  answer.body = { id: 'tacc_1' };
  await connectTelegram('chrn_1', { token: 't' });
  await getConnection('tacc_1');
  await pauseConnection('tacc_1');
  await disconnect('tacc_1');
  await approveCode('tacc_1', ' abcd2345 ');
  await decidePeer('tacc_1', { kind: 'user', external_id: '501', state: 'allowed' });
  await startSlack('chrn_1');
  await saveSlackCredentials('tacc_1', { bot_token: 'b', signing_secret: 's' });
  await startWhatsApp('chrn_1', { use_text: 'Daily store reports', attested: true });
  await saveWhatsAppCredentials('tacc_1', { token: 't', phone_number_id: '1', waba_id: '2', app_secret: 'a' });
  expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
    'GET /api/harness/v1/tag/harnesses/chrn_1/accounts',
    'POST /api/harness/v1/tag/harnesses/chrn_1/telegram',
    'GET /api/harness/v1/tag/accounts/tacc_1',
    'POST /api/harness/v1/tag/accounts/tacc_1/pause',
    'DELETE /api/harness/v1/tag/accounts/tacc_1',
    'POST /api/harness/v1/tag/accounts/tacc_1/pairing',
    'POST /api/harness/v1/tag/accounts/tacc_1/peers',
    'POST /api/harness/v1/tag/harnesses/chrn_1/slack',
    'POST /api/harness/v1/tag/accounts/tacc_1/slack-credentials',
    'POST /api/harness/v1/tag/harnesses/chrn_1/whatsapp',
    'POST /api/harness/v1/tag/accounts/tacc_1/whatsapp-credentials',
  ]);
  for (const c of calls) {
    expect(c.headers.authorization).toBe('Bearer session-test');
    expect(c.headers['content-type']).toBe('application/json');
    expect(c.headers['x-harness-workspace']).toBe('default');
  }
  expect(calls[5].body).toEqual({ code: 'ABCD2345' });
});

test('an id is one path segment, whatever it holds', async () => {
  answer.body = { id: 'x' };
  await getConnection('a/../b');
  expect(calls[0].url).toBe('/api/harness/v1/tag/accounts/a%2F..%2Fb');
});

test('a refusal is said in the server\'s words, or in plain ones by its status', async () => {
  answer = { status: 409, body: { detail: 'This harness already has a Telegram bot.' } };
  await expect(getConnection('tacc_1')).rejects.toEqual(new TagError('This harness already has a Telegram bot.', 409));
  answer = { status: 403, body: {} };
  await expect(getConnection('tacc_1')).rejects.toThrow('Only the person who connected it or an Admin can change this connection.');
  answer = { status: 404, body: null };
  await expect(getConnection('tacc_1')).rejects.toThrow('That connection no longer exists.');
});

test('an answer that is not a list is never taken for "no connections"', async () => {
  answer.body = { accounts: 'none' };
  await expect(listConnections('chrn_1')).rejects.toThrow('This could not be read just now.');
});
