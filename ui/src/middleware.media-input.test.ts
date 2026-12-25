/** @jest-environment node */
// A video model fetches the starting picture of a render through this console's sign-in gate: the vendor has no
// session here, and the link is the credential (the gateway signs it, and answers nothing for a token it did not
// make). Exactly GET and HEAD of the /api/harness/v1/media-input/ prefix are open; every other method there, the
// media server's other routes and everything else under /api/harness still need a session.
jest.mock('@/lib/selfhost-auth', () => ({
  AUTH_DISABLED: false, SELF_HOSTED: true, SESSION_COOKIE: 'hr_selfhost',
}));
jest.mock('@/lib/selfhost-gate', () => ({ askSignedIn: async () => 'no' }));

import { NextRequest } from 'next/server';
import { middleware } from './middleware';

const ORIGIN = 'http://box.example.test';
const run = (path: string, method = 'GET') => middleware(new NextRequest(`${ORIGIN}${path}`, { method }));
/** Let through to the route (NextResponse.next()), as against the gate's own answer. */
const passed = (res: Response) => res.headers.get('x-middleware-next') === '1';

test.each([
  ['GET', '/api/harness/v1/media-input/gAAAAABtoken_-x.png'],
  ['HEAD', '/api/harness/v1/media-input/gAAAAABtoken_-x.png'],
  ['GET', '/api/harness/v1/media-input/gAAAAABtoken_-x.jpg?x=1'],
])('a vendor\'s %s of %s needs no session', async (method, path) => {
  expect(passed(await run(path, method))).toBe(true);
});

test.each([
  ['POST', '/api/harness/v1/media-input/gAAAAABtoken_-x.png'],
  ['PUT', '/api/harness/v1/media-input/gAAAAABtoken_-x.png'],
  ['DELETE', '/api/harness/v1/media-input/gAAAAABtoken_-x.png'],
  ['GET', '/api/harness/v1/media-input'],                       // the prefix alone is not a picture
  ['GET', '/api/harness/v1/media-inputs/gAAAAABtoken_-x.png'],
  ['GET', '/api/harness/v1/media-input/../harnesses'],
  ['GET', '/api/harness/v1/media-input/%2e%2e/harnesses'],
  ['GET', '/api/harness/v1/mcp/media/files/med_1'],
  ['GET', '/api/harness/v1/media/med_1'],
  ['GET', '/api/harness/v1/harnesses'],
])('%s %s still needs a session', async (method, path) => {
  const res = await run(path, method);
  expect(passed(res)).toBe(false);
  expect(res.status).toBe(401);
  expect(await res.json()).toEqual({ detail: 'Sign in to continue.' });
});

test('a page whose address holds the same words still sends a visitor to sign in', async () => {
  const res = await run('/studio/v1/media-input/x');
  expect(passed(res)).toBe(false);
  expect(res.status).toBe(307);
  expect(new URL(res.headers.get('location') || '').pathname).toBe('/login');
});
