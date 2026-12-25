/** @jest-environment node */
// A request body behind the middleware is a copy that ends at 10 MB. So every route that takes a body is listed here,
// with which of the two it is: behind the middleware (small JSON), or outside it, asking the same gate itself. A new
// route without an entry fails.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { NextRequest } from 'next/server';
import { unstable_doesMiddlewareMatch as goesThrough } from 'next/experimental/testing/server';
import { config } from '@/middleware';

const SRC = join(__dirname, '..');
const TAKES_A_BODY: Record<string, 'through the middleware' | 'checks itself'> = {
  'app/api/engine/[...path]/route.ts': 'through the middleware',       // no accounts service in this edition: refused unread
  'pages/api/harness/[...relayed].ts': 'checks itself',                // files, archives, messages with their files
  'app/api/memlive/[mid]/[rid]/route.ts': 'through the middleware',    // typing; its own most is under 3 MB
  'app/api/selfhost/login/route.ts': 'through the middleware',
  'app/api/selfhost/logout/route.ts': 'through the middleware',
  'app/api/selfhost/profile/route.ts': 'through the middleware',
  'app/api/session/route.ts': 'through the middleware',                // reads no body
};
const example = (f: string) => `/${f.replace(/^(app|pages)\//, '').replace(/(\/route)?\.ts$/, '').replace(/\[\.\.\.\w+\]/, 'a/b').replace(/\[\w+\]/g, 'x')}`;
const through = (url: string, headers: Record<string, string> = {}) => goesThrough({ config, url, headers, nextConfig: {} });

test('every route that takes a body is listed', () => {
  const all = readdirSync(SRC, { recursive: true }) as string[];
  const taking = all.filter((f) => /^app\/(.*\/)?route\.tsx?$/.test(f)).filter((f) => /export (async function|const|function) (POST|PUT|PATCH)\b|export \{[^}]*\b(POST|PUT|PATCH)\b/.test(readFileSync(join(SRC, f), 'utf8')));
  // every handler of pages/api takes every method
  expect([...taking, ...all.filter((f) => /^pages\/.*\.tsx?$/.test(f))].sort()).toEqual(Object.keys(TAKES_A_BODY).sort());
});

test.each(Object.entries(TAKES_A_BODY))('%s: %s', (f, how) => {
  // an `Upgrade` a client only offers changes nothing: curl --http2 names h2c on every plain request
  for (const h of [{}, { upgrade: 'h2c' }, { upgrade: 'h2c', connection: 'Upgrade, HTTP2-Settings' }, { upgrade: 'websocket' }]) {
    expect(through(example(f), h as Record<string, string>)).toBe(how === 'through the middleware');
  }
  // the one outside runs proxy.ts, which asks before anything else (below)
  expect(/api\/harness\/\[\.\.\.path\]\/proxy'/.test(readFileSync(join(SRC, f), 'utf8'))).toBe(how === 'checks itself');
});

test('everything else goes through the middleware, a WebSocket to any address too', () => {
  for (const u of ['/', '/studio', '/api/harness', '/api/harnessx/a', '/api/anything/new', '/data/workspaces/s/a.png', '/kits/a']) expect([u, through(u)]).toEqual([u, true]);
  for (const u of ['/api/harness/v1/realtime/connect', '/api/harness/v1/x', '/_next/static/x', '/studio']) {
    for (const [upgrade, connection] of [['websocket', 'Upgrade'], ['WebSocket', 'keep-alive, upgrade']]) expect([u, through(u, { upgrade, connection })]).toEqual([u, true]);
  }
});

test('an address under /api/harness/ that could mean another place goes through the middleware', () => {
  for (const u of ['../selfhost/profile', '%2e%2e/selfhost/profile', '..%2fselfhost', 'x/../../engine', 'x/%2E./y', '..%5Cselfhost', 'x/..', './x', 'x%2F..%2Fy']) {
    // as it is asked for: URL() would resolve the steps
    expect([u, new RegExp(`^${config.matcher[0]}$`).test(`/api/harness/${u}`)]).toEqual([u, true]);
  }
  for (const u of ['v1/files', 'v1/environments/e/files/notes..old.txt', 'v1/environments/e/files/.env.example', 'v1/environments/e/files/a%20b...c']) expect([u, through(`/api/harness/${u}`)]).toEqual([u, false]);
});

describe('/api/harness/ asks the gate itself', () => {
  const env = { ...process.env };
  const load = async () => {
    jest.resetModules();
    process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '0', HR_AUTH_USER: 'alice', HR_AUTH_PASSWORD: 'pw-one-two', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
    const asked = jest.fn(async (_u: string, _i: { body?: unknown; redirect?: string; headers: Record<string, string> }) => Response.json(_u.endsWith('/api/selfhost/signed-in') ? { state: 'yes' } : { ok: 1 }));
    global.fetch = asked as unknown as typeof fetch;
    const route = await import('@/app/api/harness/[...path]/proxy');
    const { middleware } = await import('@/middleware');
    const { mintSession } = await import('./selfhost-auth');
    const call = (method: string, path: string, headers: Record<string, string> = {}, body?: BodyInit) => {
      const req = new NextRequest(`https://box.example.test/api/harness/${path}`, { method, headers, body, duplex: 'half' } as ConstructorParameters<typeof NextRequest>[1]);
      const h = route[(method === 'HEAD' ? 'GET' : method) as 'GET'] as (r: NextRequest, c: { params: Promise<{ path: string[] }> }) => Promise<Response>;
      return h(req, { params: Promise.resolve({ path: path.split('/') }) });
    };
    return { asked, call, middleware, cookie: `hr_selfhost=${await mintSession()}` };
  };
  afterAll(() => { process.env = env; });

  test.each(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])('%s without a sign-in is refused, and nothing goes on', async (method) => {
    const { asked, call, middleware } = await load();
    const res = await call(method, 'v1/files');
    const same = await middleware(new NextRequest('https://box.example.test/api/selfhost/profile'));
    expect([res.status, await res.text(), res.headers.get('cache-control')]).toEqual([401, await same.text(), same.headers.get('cache-control')]);
    expect(asked).not.toHaveBeenCalled();
  });

  test('what needs no sign-in passes, and only that', async () => {
    const { asked, call } = await load();
    for (const [m, p, h, ok] of [['GET', 'v1/uhp', {}, 1], ['GET', 'share/t', {}, 1], ['POST', 'v1/tag/hooks/slack/a', {}, 1], ['GET', 'v1/media-input/t', {}, 1], ['HEAD', 'v1/media-input/t', {}, 1],
      ['POST', 'v1/media-input/t', {}, 0], ['PUT', 'v1/media-input/t', {}, 0], ['POST', 'v1/files', { authorization: 'Bearer sk-hr-x' }, 1], ['POST', 'v1/files', { authorization: 'Basic eA==' }, 0], ['GET', 'v1/a.png', {}, 0]] as const) {
      asked.mockClear();
      const res = await call(m, p, h as Record<string, string>);
      expect([m, p, res.status, asked.mock.calls.length]).toEqual([m, p, ok ? 200 : 401, ok]);
      if (ok) expect(asked.mock.calls[0][1].headers['x-harness-internal']).toBeUndefined();
    }
  });

  test('a signed-in body goes on as it comes, not gathered first', async () => {
    const { asked, call, cookie } = await load();
    let given = 0;
    const body = new ReadableStream<Uint8Array>({ pull(c) { given += 1; c.enqueue(new Uint8Array(1 << 20)); if (given === 11) c.close(); } }, { highWaterMark: 0 });
    let first = 0; let bytes = 0;
    asked.mockImplementation(async (_u, i) => {
      first = given;
      for await (const chunk of i.body as AsyncIterable<Uint8Array>) bytes += chunk.byteLength;
      return Response.json({ ok: 1 });
    });
    expect((await call('POST', 'v1/files', { cookie }, body)).status).toBe(200);
    expect(first).toBeLessThan(3);
    expect(bytes).toBe(11 << 20);
    expect(asked.mock.calls[0][1].redirect).toBe('error');       // or fetch keeps a copy of all of it until the end
    await call('GET', 'v1/files', { cookie });
    expect(asked.mock.calls[1][1].redirect).toBeUndefined();
  });

  test('behind the middleware a body past what it hands on is refused, not cut', async () => {
    const { middleware, cookie } = await load();
    const at = async (n: number) => (await middleware(new NextRequest('https://box.example.test/api/selfhost/profile', { method: 'PUT', headers: { cookie, 'content-length': String(n) } }))).status;
    expect([await at(10 * 1024 * 1024), await at(10 * 1024 * 1024 + 1)]).toEqual([200, 413]);
  });
});
