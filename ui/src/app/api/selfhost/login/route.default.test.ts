/** @jest-environment node */
// #878: the password the README once published never signs anyone in, even on a console started
// without the image's entrypoint (which replaces it with a random one at first boot). Unset is no
// password at all: sign-in is refused, and a cookie signed with the published credentials does
// not verify. The profile page cannot set it either.
import { createHmac, webcrypto } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { NextRequest } from 'next/server';

const env = { ...process.env };
const cryptoDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
const store = mkdtempSync(join(tmpdir(), 'harnessrouter-default-'));

async function load(password: string | undefined) {
  process.env = { ...env };
  process.env.NEXT_PUBLIC_HR_EDITION = 'selfhost';
  process.env.HR_AUTH_DISABLED = '0';
  delete process.env.HR_AUTH_USER;
  if (password === undefined) delete process.env.HR_AUTH_PASSWORD;
  else process.env.HR_AUTH_PASSWORD = password;
  process.env.HR_AUTH_STORE = join(store, 'none.json');
  delete process.env.HR_SESSION_KEY;
  jest.resetModules();
  const login = await import('./route');
  const profile = await import('../profile/route');
  const auth = await import('@/lib/selfhost-auth');
  return { login, profile, auth };
}

const signIn = (POST: (r: NextRequest) => Promise<Response>, username: string, password: string) => POST(
  new NextRequest('https://instance.example/api/selfhost/login',
    { method: 'POST', body: JSON.stringify({ username, password }) }));

/** A cookie as the old code minted it, signed with the published credentials. */
function forged(): string {
  const body = `v1.${Date.now() + 3_600_000}`;
  const sig = createHmac('sha256', 'hr-selfhost:harnessrouter:harnessrouter').update(body).digest('hex');
  return `${body}.${sig}`;
}

beforeAll(() => {
  Object.defineProperty(globalThis, 'crypto', { value: webcrypto, configurable: true });
});

afterAll(() => {
  process.env = env;
  if (cryptoDescriptor) Object.defineProperty(globalThis, 'crypto', cryptoDescriptor);
  else Reflect.deleteProperty(globalThis, 'crypto');
  rmSync(store, { recursive: true, force: true });
});

test.each([[undefined], ['harnessrouter'], ['']])(
  'with HR_AUTH_PASSWORD %j the published credentials do not sign in', async (password) => {
    const { login } = await load(password);
    for (const pw of ['harnessrouter', '']) {
      const res = await signIn(login.POST, 'harnessrouter', pw);
      expect(res.status).toBe(401);
      expect(res.headers.get('set-cookie')).toBeNull();
    }
  });

test.each([[undefined], ['harnessrouter']])(
  'with HR_AUTH_PASSWORD %j a cookie signed with the published credentials does not verify', async (password) => {
    const { auth } = await load(password);
    expect(await auth.sessionValid(forged())).toBe(false);
  });

test('a real password still signs in, and its cookie verifies', async () => {
  const { login, auth } = await load('a-real-password');
  const res = await signIn(login.POST, 'harnessrouter', 'a-real-password');
  expect(res.status).toBe(200);
  const cookie = res.headers.get('set-cookie')!.split(';')[0].split('=')[1];
  expect(await auth.sessionValid(cookie)).toBe(true);
  expect(await auth.sessionValid(forged())).toBe(false);
});

test('the profile page will not set the published password', async () => {
  const { profile } = await load('a-real-password');
  const res = await profile.PUT(new NextRequest('https://instance.example/api/selfhost/profile', {
    method: 'PUT', body: JSON.stringify({ currentPassword: 'a-real-password', newPassword: 'harnessrouter' }),
  }));
  expect(res.status).toBe(400);
  expect((await res.json()).detail).toMatch(/published/);
});
