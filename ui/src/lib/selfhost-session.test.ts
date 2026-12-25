/** @jest-environment node */
// Signing out ends the session on the server: through the real sign-in, sign-out and middleware, with a real file.
import { createHash, createHmac } from 'node:crypto';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { NextRequest } from 'next/server';

jest.mock('undici', () => ({ Agent: class { constructor() { /* no connection pool in a test */ } } }));

const env = { ...process.env };
const BOX = 'https://box.example.test';
let dir: string;
let list: string;

/** The console as it is after a start: every module read again, with the environment as it is now. */
async function start() {
  jest.resetModules();
  return {
    login: (await import('@/app/api/selfhost/login/route')).POST,
    logout: (await import('@/app/api/selfhost/logout/route')).POST,
    profile: await import('@/app/api/selfhost/profile/route'),
    harness: await import('@/app/api/harness/[...path]/proxy'),
    file: await import('@/app/[harness]/[sid]/workspace/[...fpath]/route'),
    live: await import('@/app/api/memlive/[mid]/[rid]/route'),
    gate: (await import('@/middleware')).middleware,
    s: await import('@/lib/selfhost-session'),
  };
}
type Console = Awaited<ReturnType<typeof start>>;
const req = (path: string, cookie?: string, init: { method?: string; body?: string; headers?: Record<string, string> } = {}) =>
  new NextRequest(`${BOX}${path}`, { ...init, headers: { ...(cookie ? { cookie: `hr_selfhost=${cookie}` } : {}), ...init.headers } });
const cookieOf = (r: Response) => r.headers.get('set-cookie')!.split(';')[0].split('=')[1];
const signIn = async (c: Console, password = 'pw-one-two') =>
  cookieOf(await c.login(req('/api/selfhost/login', undefined, { method: 'POST', body: JSON.stringify({ username: 'alice', password }) })));
/** What this server's calls out get: `answer` for the gateway, and for the middleware's own question the real route. */
const answering = (answer: (...a: Parameters<typeof fetch>) => Promise<Response>) => {
  const mock = jest.fn(async (...a: Parameters<typeof fetch>) => {
    if (String(a[0]) !== 'http://127.0.0.1:3000/api/selfhost/signed-in') return answer(...a);
    return (await import('@/app/api/selfhost/signed-in/route')).GET(new NextRequest(String(a[0]), { headers: a[1]!.headers }));
  });
  global.fetch = mock as unknown as typeof fetch;
  return mock;
};
const signOut = (c: Console, cookie?: string) => c.logout(req('/api/selfhost/logout', cookie, { method: 'POST' }));
const old = (expires: number) => {
  const body = `v1.${expires}`;
  return `${body}.${createHmac('sha256', 'hr-selfhost:alice:pw-one-two').update(body).digest('hex')}`;
};
const hash = (cookie: string) => createHash('sha256').update(cookie).digest('hex');

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'hr-signout-'));
  list = join(dir, 'selfhost-signed-out.json');
  process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '0', HR_AUTH_USER: 'alice', HR_AUTH_PASSWORD: 'pw-one-two',
    HR_AUTH_STORE: join(dir, 'selfhost-auth.json'), HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  delete process.env.HR_SESSION_KEY;
  delete process.env.PORT;
  delete process.env.HOSTNAME;
  answering(async () => Response.json({}));
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  chmodSync(dir, 0o700);
  rmSync(dir, { recursive: true, force: true });
  jest.restoreAllMocks();
});
afterAll(() => { process.env = env; });

test('a signed-out cookie is refused, and only that one', async () => {
  const c = await start();
  const [one, two] = [await signIn(c), await signIn(c)];
  expect((await c.gate(req('/api/selfhost/session', one))).status).toBe(200);
  const res = await signOut(c, one);
  expect(res.status).toBe(200);
  expect(res.headers.get('set-cookie')).toMatch(/^hr_selfhost=; Path=\/; Max-Age=0/);
  expect((await c.gate(req('/api/selfhost/session', one))).status).toBe(401);
  expect((await c.gate(req('/studio', one))).headers.get('location')).toBe(`${BOX}/login?next=%2Fstudio`);
  expect(await c.s.signedIn(two)).toBe('yes');
});

test.each(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])('the relay refuses it itself, and the gateway is not asked: %s', async (method) => {
  const c = await start();
  const one = await signIn(c);
  const gateway = answering(async () => Response.json({ ok: 1 }));
  const call = () => c.harness[(method === 'HEAD' ? 'GET' : method) as 'GET'](req('/api/harness/v1/files', one, { method }), { params: Promise.resolve({ path: ['v1', 'files'] }) });
  expect((await call()).status).toBe(method === 'OPTIONS' ? 204 : 200);
  await signOut(c, one);
  gateway.mockClear();
  const res = await call();
  expect([res.status, method === 'HEAD' ? '' : await res.text()]).toEqual([401, method === 'HEAD' ? '' : '{"detail":"Sign in to continue."}']);
  expect(gateway).not.toHaveBeenCalled();
});

test('two sign-ins in the same millisecond are two sessions', async () => {
  const c = await start();
  jest.spyOn(Date, 'now').mockReturnValue(1_900_000_000_000);
  expect(await signIn(c)).not.toBe(await signIn(c));
});

test('a cookie from before the update still signs in, and can be signed out', async () => {
  const c = await start();
  const cookie = old(Date.now() + 60_000);
  expect(await c.s.signedIn(cookie)).toBe('yes');
  expect((await signOut(c, cookie)).status).toBe(200);
  expect(await c.s.signedIn(cookie)).toBe('no');
});

test('another spelling of a signed-out cookie is no way in', async () => {
  const c = await start();
  for (const cookie of [await signIn(c), old(Date.now() + 60_000)]) {
    await signOut(c, cookie);
    const [v, t, ...rest] = cookie.split('.');
    for (const other of [cookie.toUpperCase(), ` ${cookie}`, `${cookie} `, `${cookie}\n`, `${cookie}.`, [v, `0${t}`, ...rest].join('.'), [v, `+${t}`, ...rest].join('.'),
      `%76${cookie.slice(1)}`]) expect((await c.gate(req('/api/selfhost/session', encodeURIComponent(other)))).status).toBe(401);
    expect((await c.gate(req('/api/selfhost/session', `%76${cookie.slice(1)}`))).status).toBe(401);
  }
});

test('it is still signed out after a restart', async () => {
  const c = await start();
  const cookie = await signIn(c);
  await signOut(c, cookie);
  expect(await (await start()).s.signedIn(cookie)).toBe('no');
});

test('the list holds the hash and the end of the cookie, for the owner alone, and nothing half written', async () => {
  const c = await start();
  const cookie = await signIn(c);
  await signOut(c, cookie);
  expect(JSON.parse(readFileSync(list, 'utf8'))).toEqual({ ended: { [hash(cookie)]: Number(cookie.split('.')[1]) } });
  expect(statSync(list).mode & 0o777).toBe(0o600);
  expect(readdirSync(dir)).toEqual(['selfhost-signed-out.json']);
});

test.each(['sign-out', 'sign-in'])('an entry goes at the next %s once its cookie has run out', async (at) => {
  const c = await start();
  const soon = old(Date.now() + 60_000);
  const long = await signIn(c);
  await signOut(c, soon);
  await signOut(c, long);
  const next = await signIn(c);
  jest.spyOn(Date, 'now').mockReturnValue(Date.now() + 120_000);
  if (at === 'sign-out') await signOut(c, next); else await signIn(c);
  const left = Object.keys(JSON.parse(readFileSync(list, 'utf8')).ended);
  expect(left).toEqual(at === 'sign-out' ? [hash(long), hash(next)] : [hash(long)]);
});

test('what is no session of ours is not written down', async () => {
  const c = await start();
  for (const cookie of [undefined, 'x', old(Date.now() - 1), `${old(Date.now() + 60_000).slice(0, -1)}x`,
    old(Date.now() + 60_000).replace(/.{64}$/, '0'.repeat(64))]) expect((await signOut(c, cookie)).status).toBe(200);
  expect(existsSync(list)).toBe(false);
});

test('a sign-out that cannot be written down says so, keeps the cookie and the session', async () => {
  const c = await start();
  const cookie = await signIn(c);
  jest.spyOn(jest.requireActual<typeof import('node:fs')>('node:fs'), 'renameSync').mockImplementation(() => { throw Object.assign(new Error('full'), { code: 'ENOSPC' }); });
  const res = await signOut(c, cookie);
  expect(res.status).toBe(503);
  expect(res.headers.get('set-cookie')).toBeNull();
  expect(await res.json()).toEqual({ detail: "Logging out didn't work. Try again in a moment." });
  expect(await c.s.signedIn(cookie)).toBe('yes');
  expect(readdirSync(dir)).toEqual([]);
});

const BROKEN: [string, () => void][] = [
  ['a folder', () => mkdirSync(list)], ['cut short', () => writeFileSync(list, '{"ended":{"')], ['empty', () => writeFileSync(list, '')],
  ['null', () => writeFileSync(list, 'null')], ['another shape', () => writeFileSync(list, '{"ended":["x"]}')], ['a bad entry', () => writeFileSync(list, '{"ended":{"x":1}}')],
];
describe.each(BROKEN)('while the list is %s', (_name, breakIt) => {
  let c: Console;
  let cookie: string;
  const sent: string[] = [];
  let mock: ReturnType<typeof answering>;
  beforeEach(async () => {
    c = await start();
    cookie = await signIn(c);
    breakIt();
    sent.length = 0;
    mock = answering(async (u) => { sent.push(String(u)); return new Response('{}'); });
  });

  test('nobody is let through, and the cookie is kept', async () => {
    const asked: Response[] = [
      await c.gate(req('/studio', cookie)),
      await c.gate(req('/api/harness/v1/sessions', cookie)),
      await c.gate(req('/data/workspaces/s/a.png', cookie)),
      await c.harness.GET(req('/api/harness/v1/sessions', cookie), { params: Promise.resolve({ path: ['v1', 'sessions'] }) }),
      await c.file.GET(req('/h/s/workspace/a.png', cookie), { params: Promise.resolve({ harness: 'h', sid: 's', fpath: ['a.png'] }) }),
      await c.live.GET(req('/api/memlive/m/r?c=12345678', cookie), { params: Promise.resolve({ mid: 'm', rid: 'r' }) }),
      await c.live.POST(req('/api/memlive/m/r', cookie, { method: 'POST', body: '{}' }), { params: Promise.resolve({ mid: 'm', rid: 'r' }) }),
    ];
    for (const r of asked) {
      expect(r.status).toBe(503);
      expect(await r.text()).toContain('Try again in a moment.');
      expect(r.headers.get('set-cookie')).toBeNull();
    }
    for (const r of asked.slice(0, 4)) {   // the gate's own answer, also where next.config.ts sets no headers
      expect(r.headers.get('x-content-type-options')).toBe('nosniff');
      expect(r.headers.get('content-security-policy')).toMatch(/^sandbox allow-scripts; .*frame-ancestors 'none'$/);
    }
    expect(sent).toEqual([]);
    const call = await c.gate(req('/api/harness/v1/realtime/connect?token=t', cookie, { headers: { upgrade: 'websocket' } }));
    expect(call.headers.get('x-middleware-rewrite')).not.toContain('token');
  });

  test('a call with a key goes on by its key alone', async () => {
    const r = req('/api/harness/v1/sessions', cookie, { headers: { authorization: 'Bearer sk-hr-x' } });
    expect((await c.gate(r)).status).toBe(200);
    await c.harness.GET(r, { params: Promise.resolve({ path: ['v1', 'sessions'] }) });
    const headers = mock.mock.calls[0][1]!.headers as Record<string, string>;
    expect(headers.authorization).toBe('Bearer sk-hr-x');
    expect(headers['x-harness-internal']).toBeUndefined();
  });

  test('signing out says that it did not work', async () => {
    const res = await signOut(c, cookie);
    expect(res.status).toBe(503);
    expect(res.headers.get('set-cookie')).toBeNull();
  });
});

test('changed sign-in details end every session', async () => {
  const c = await start();
  const [one, two] = [await signIn(c), old(Date.now() + 60_000)];
  jest.useFakeTimers();                          // the route ends the process half a second later
  let mine: string;
  try {
    const res = await c.profile.PUT(req('/api/selfhost/profile', one, { method: 'PUT', body: JSON.stringify({ currentPassword: 'pw-one-two', newPassword: 'pw-three-four' }) }));
    expect(res.status).toBe(200);
    mine = cookieOf(res);
  } finally { jest.clearAllTimers(); jest.useRealTimers(); }
  const stored = JSON.parse(readFileSync(process.env.HR_AUTH_STORE!, 'utf8'));
  process.env.HR_SESSION_KEY = `${stored.user}:${stored.hash}`;      // as docker/entrypoint.sh starts it again
  const after = await start();
  expect([await after.s.signedIn(one), await after.s.signedIn(two), await after.s.signedIn(mine)]).toEqual(['no', 'no', 'yes']);
});

describe('the middleware asks this server', () => {
  const asked = async (answer: (...a: Parameters<typeof fetch>) => Promise<Response>, cookie?: string) => {
    const c = await start();
    const mine = cookie ?? await signIn(c);
    const mock = jest.fn(answer);
    global.fetch = mock as unknown as typeof fetch;
    return { status: (await c.gate(req('/api/harness/v1/sessions', mine))).status, calls: mock.mock.calls, mine };
  };

  test.each([['is refused', async () => { throw new TypeError('no'); }], ['is a 500', async () => new Response('{"state":"yes"}', { status: 500 })],
    ['is no JSON', async () => new Response('<p>yes')], ['is another word', async () => Response.json({ state: true })], ['is unknown', async () => Response.json({ state: 'unknown' })]])(
    'and lets nobody through when the answer %s', async (_n, answer) => { expect((await asked(answer)).status).toBe(503); });

  test.each([[{}, 'http://127.0.0.1:3000'], [{ HOSTNAME: '0.0.0.0', PORT: '8080' }, 'http://127.0.0.1:8080'], [{ HOSTNAME: '10.0.0.7' }, 'http://10.0.0.7:3000'], [{ HOSTNAME: '::' }, 'http://127.0.0.1:3000'], [{ HOSTNAME: '::1' }, 'http://[::1]:3000']])(
    'where it listens (%j), with the cookie and nothing else of the request', async (set, at) => {
      Object.assign(process.env, set);
      const { status, calls, mine } = await asked(async () => Response.json({ state: 'yes' }));
      expect(status).toBe(200);
      expect(calls.map(([u, i]) => [u, i!.headers, i!.redirect])).toEqual([[`${at}/api/selfhost/signed-in`, { cookie: `hr_selfhost=${mine}` }, 'error']]);
    });

  test('only about a cookie that is its own', async () => {
    const { status, calls } = await asked(async () => Response.json({ state: 'yes' }), 'v1.9999999999999.00');
    expect([status, calls.length]).toEqual([401, 0]);
  });

  test('by a route that needs no sign-in itself', async () => {
    const c = await start();
    expect((await c.gate(req('/api/selfhost/signed-in'))).headers.get('x-middleware-next')).toBe('1');
  });
});

describe('an open stream', () => {
  const events = () => {
    let out!: ReadableStreamDefaultController<Uint8Array>;
    const gone = jest.fn();
    const body = new ReadableStream<Uint8Array>({ start(c) { out = c; }, cancel: gone });
    answering(async () => new Response(body, { headers: { 'content-type': 'text/event-stream' } }));
    return { say: (t: string) => out.enqueue(new TextEncoder().encode(t)), end: () => out.close(), gone };
  };
  const open = async (c: Console, cookie: string) =>
    (await c.harness.GET(req('/api/harness/v1/x', cookie), { params: Promise.resolve({ path: ['v1', 'x'] }) })).body!.getReader();
  const text = (r: ReadableStreamReadResult<Uint8Array>) => (r.done ? 'END' : new TextDecoder().decode(r.value));
  const soon = (r: Promise<ReadableStreamReadResult<Uint8Array>>) => Promise.race([r.then(text), new Promise<string>((done) => { setTimeout(done, 300, 'STILL OPEN'); })]);

  test('ends when its session is signed out, and no other does', async () => {
    const c = await start();
    const [one, two] = [await signIn(c), await signIn(c)];
    const a = events();
    const first = await open(c, one);
    a.say('data: 1\n\n');
    expect(text(await first.read())).toBe('data: 1\n\n');
    const other = events();
    const second = await open(c, two);
    const waiting = first.read();
    await signOut(c, one);
    expect(await soon(waiting)).toBe('END');
    expect(a.gone).toHaveBeenCalled();
    expect(other.gone).not.toHaveBeenCalled();
    other.say('data: 2\n\n');
    expect(text(await second.read())).toBe('data: 2\n\n');
    other.end();
    expect(text(await second.read())).toBe('END');
  });

  test('that opens while its session is signed out ends at once', async () => {
    const c = await start();
    const cookie = await signIn(c);
    const e = events();
    const answer = global.fetch;
    answering(async (...a) => { await signOut(c, cookie); return answer(...a); });
    expect(await soon((await open(c, cookie)).read())).toBe('END');
    expect(e.gone).toHaveBeenCalled();
  });

  test('is forgotten once it has ended', async () => {
    const c = await start();
    const cookie = await signIn(c);
    const all = () => (globalThis as unknown as Record<symbol, Map<string, unknown>>)[Symbol.for('harnessrouter.selfhost.open-streams')];
    const e = events();
    const r = await open(c, cookie);
    expect(all().size).toBe(1);
    e.end();
    await r.read();
    expect(all().size).toBe(0);
  });

  test('a record open for editing ends too', async () => {
    const c = await start();
    const cookie = await signIn(c);
    // the document itself is hub.test.ts's; here it only says that it is open, and hears that it was left
    const left = jest.fn();
    const { hub } = await import('@/lib/memlive/hub');
    jest.spyOn(hub, 'join').mockImplementation(async (_m, _r, _c, _w, send) => { send('hello', {}); return left; });
    const res = await c.live.GET(req('/api/memlive/m/r?c=12345678', cookie), { params: Promise.resolve({ mid: 'm', rid: 'r' }) });
    expect(res.status).toBe(200);
    const r = res.body!.getReader();
    await signOut(c, cookie);
    expect(text(await r.read())).toContain('event: hello');
    expect(await soon(r.read())).toBe('END');
    expect(left).toHaveBeenCalledTimes(1);
  });
});
