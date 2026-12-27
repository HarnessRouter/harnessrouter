/** @jest-environment node */
// A voice call's WebSocket goes through this console to the voice server beside it, for a signed-in person and with the
// call's one-time token. Every other WebSocket is sent there with no token, so that it is refused at once and not left
// open; and none takes the console's sign-in along.
const mockAuth = { signedIn: false };
jest.mock('@/lib/selfhost-auth', () => ({
  AUTH_DISABLED: false, SELF_HOSTED: true, SESSION_COOKIE: 'hr_selfhost',
}));
jest.mock('@/lib/selfhost-gate', () => ({ askSignedIn: async () => (mockAuth.signedIn ? 'yes' : 'no') }));

import { NextRequest } from 'next/server';
import { middleware } from './middleware';

const CONNECT = '/api/harness/v1/realtime/connect?token=t_1&model=x';
const HARNESS = 'http://127.0.0.1:8790/v1/realtime/connect';
const run = async (path: string, signedIn: boolean, extra: Record<string, string> = {}) => {
  mockAuth.signedIn = signedIn;
  const res = await middleware(new NextRequest(`http://box.example.test${path}`, { headers: {
    upgrade: 'websocket', connection: 'Upgrade', 'sec-websocket-key': 'k', 'sec-websocket-version': '13', cookie: 'hr_selfhost=s', 'x-org-id': 'o', ...extra } }));
  return { to: res.headers.get('x-middleware-rewrite'), sent: (res.headers.get('x-middleware-override-headers') || '').split(',').sort() };
};

test('a signed-in call goes to the voice server with its token, and without the sign-in', async () => {
  const { to, sent } = await run(CONNECT, true);
  expect(to).toBe(`${HARNESS}?token=t_1`);
  expect(sent).toEqual(['connection', 'sec-websocket-key', 'sec-websocket-version', 'upgrade']);
});

test('a call on an API key goes there too, and the key does not', async () => {
  const { to, sent } = await run(CONNECT, false, { authorization: 'Bearer sk-hr-x' });
  expect(to).toBe(`${HARNESS}?token=t_1`);
  expect(sent).not.toContain('authorization');
});

test.each([[CONNECT, false], ['/api/harness/v1/realtime/connect', true], ['/api/harness/v1/realtime/sessions?token=t_1', true],
  ['/api/harness/v1/realtime/connect/../sessions?token=t_1', true], ['/studio?token=t_1', true], ['/_next/x.js?token=t_1', false]])(
  'a WebSocket to %s (signed in: %s) is sent on with no token', async (path, signedIn) => {
    const { to, sent } = await run(path, signedIn);
    expect(to).toBe(HARNESS);
    expect(sent).not.toContain('cookie');
  });

test('the voice server of another port is reached there', async () => {
  process.env.HR_REALTIME_HARNESS_PORT = '9001';
  try { expect((await run(CONNECT, true)).to).toBe('http://127.0.0.1:9001/v1/realtime/connect?token=t_1'); } finally { delete process.env.HR_REALTIME_HARNESS_PORT; }
});
