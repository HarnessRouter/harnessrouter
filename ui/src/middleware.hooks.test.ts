/** @jest-environment node */
// A chat app's webhooks reach the gateway through this console's sign-in gate: Telegram, Slack and Meta have no
// session here, and the gateway checks each request against its platform's secret or signature itself. Exactly
// the /api/harness/v1/tag/hooks/ prefix is open; every other address under /api/harness, the chat connections'
// own management routes among them, still needs a session, and so do the pages.
jest.mock('@/lib/selfhost-auth', () => ({
  AUTH_DISABLED: false, SELF_HOSTED: true, SESSION_COOKIE: 'hr_selfhost',
}));
jest.mock('@/lib/selfhost-gate', () => ({ askSignedIn: async () => 'no' }));

import { NextRequest } from 'next/server';
import { middleware } from './middleware';

const ORIGIN = 'http://box.example.test';
const run = (path: string, method = 'POST', headers: Record<string, string> = {}) =>
  middleware(new NextRequest(`${ORIGIN}${path}`, { method, headers }));
/** Let through to the route (NextResponse.next()), as against the gate's own answer. */
const passed = (res: Response) => res.headers.get('x-middleware-next') === '1';

test.each([
  ['POST', '/api/harness/v1/tag/hooks/telegram/tacc_1'],
  ['POST', '/api/harness/v1/tag/hooks/slack/tacc_2/events'],
  ['POST', '/api/harness/v1/tag/hooks/slack/tacc_2/interactivity'],
  ['POST', '/api/harness/v1/tag/hooks/whatsapp/tacc_3'],
  ['GET', '/api/harness/v1/tag/hooks/whatsapp/tacc_3?hub.mode=subscribe&hub.challenge=1158201444&hub.verify_token=vt-test'],
])('a platform\'s %s to %s needs no session', async (method, path) => {
  const res = await run(path, method, { 'x-slack-signature': 'v0=00', 'x-slack-request-timestamp': '1790000000' });
  expect(passed(res)).toBe(true);
});

test.each([
  ['GET', '/api/harness/v1/tag/harnesses/chrn_1/accounts'],
  ['POST', '/api/harness/v1/tag/harnesses/chrn_1/telegram'],
  ['GET', '/api/harness/v1/tag/accounts/tacc_1'],
  ['POST', '/api/harness/v1/tag/accounts/tacc_1/pause'],
  ['DELETE', '/api/harness/v1/tag/accounts/tacc_1'],
  ['POST', '/api/harness/v1/tag/hooks'],                       // the prefix alone is not a hook
  ['POST', '/api/harness/v1/tag/hooksx/telegram/tacc_1'],
  ['POST', '/api/harness/v1/tag/hooks/../accounts/tacc_1/pause'],
  ['POST', '/api/harness/v1/tag/hooks/%2e%2e/accounts/tacc_1/pause'],
  ['GET', '/api/harness/v1/harnesses'],
  ['POST', '/api/harness/v1/responses'],
])('%s %s still needs a session', async (method, path) => {
  const res = await run(path, method);
  expect(passed(res)).toBe(false);
  expect(res.status).toBe(401);
});

test('a page under the same words still sends a visitor to sign in', async () => {
  const res = await run('/studio/chrn_1?tab=publish&ch=telegram', 'GET');
  expect(passed(res)).toBe(false);
  expect(res.status).toBe(307);
  expect(new URL(res.headers.get('location') || '').pathname).toBe('/login');
});
