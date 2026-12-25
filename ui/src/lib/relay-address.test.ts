/** @jest-environment node */
// The relay's page route (pages/api/harness): the gateway is asked for the address the sign-in gate judged, whatever
// the query names. With Next's own matching of a route's segment and its query.
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { getRouteMatcher } from 'next/dist/shared/lib/router/utils/route-matcher';
import { getRouteRegex } from 'next/dist/shared/lib/router/utils/route-regex';

const dir = join(__dirname, '..', 'pages', 'api', 'harness');
const file = readdirSync(dir)[0];
const page = `/api/harness/${file.replace(/\.ts$/, '')}`;
const env = { ...process.env };
let server: http.Server; const asked = jest.fn(async (_u: string) => Response.json({ ok: 1 }));

beforeAll(async () => {
  jest.resetModules();
  process.env = { ...env, NEXT_PUBLIC_HR_EDITION: 'selfhost', HR_AUTH_DISABLED: '0', HR_AUTH_USER: 'alice', HR_AUTH_PASSWORD: 'pw-one-two', HARNESS_INTERNAL_KEY: 'k', HARNESS_GATEWAY_URL: 'http://gateway.test' };
  const { default: handler } = await import(join(dir, file));
  server = http.createServer((q, r) => {
    const u = new URL(q.url || '/', 'http://x');
    const segments = getRouteMatcher(getRouteRegex(page))(u.pathname) || {};
    // as Next hands it over: the segment's own value, and a query parameter of that name is gone
    for (const name of Object.keys(segments)) u.searchParams.delete(name);
    q.url = u.pathname + u.search;
    void handler(Object.assign(q, { query: { ...Object.fromEntries(u.searchParams), ...segments } }), r);
  });
  await new Promise<void>((r) => { server.listen(0, '127.0.0.1', r); });
});
afterAll(() => { process.env = env; server.closeAllConnections(); server.close(); });

const get = async (address: string) => {
  const real = global.fetch; asked.mockClear();
  const at = `http://127.0.0.1:${(server.address() as AddressInfo).port}/api/harness/${address}`;
  const said = new Promise<number>((done, fail) => { http.get(at, (r) => { r.resume(); done(r.statusCode || 0); }).on('error', fail); });
  global.fetch = asked as unknown as typeof fetch;
  try { return [await said, ...asked.mock.calls.map((c) => c[0])]; } finally { global.fetch = real; }
};

test.each(['path=v1&path=sessions', 'path=v1/sessions', 'relayed=v1&relayed=sessions', 'nxtPpath=v1/sessions', 'nxtPrelayed=v1/sessions'])('a query cannot name another address: %s', async (query) => {
  const [status, ...urls] = await get(`v1/uhp?${query}`);
  expect([status, urls.map((u) => new URL(String(u)).pathname)]).toEqual([200, ['/v1/uhp']]);
  expect(await get(`v1/sessions?${query.replace(/sessions/g, 'uhp')}`)).toEqual([401]);
});

test('a parameter called path arrives', async () => {
  expect(await get('v1/uhp?path=a&path=b&x=1')).toEqual([200, 'http://gateway.test/v1/uhp?path=a&path=b&x=1']);
});
