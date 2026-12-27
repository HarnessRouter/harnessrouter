/** @jest-environment node */
// The console's question to its own address (selfhost-gate.ts) never goes to a proxy, also where Node is told to use
// one. With what docker/entrypoint.sh gives the console, in a Node of its own, against a proxy that answers wrongly.
import { execFile, execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { join } from 'node:path';

const entrypoint = readFileSync(join(__dirname, '..', '..', '..', 'docker', 'entrypoint.sh'), 'utf8');
const from = entrypoint.indexOf('console_no_proxy() {');
const fn = entrypoint.slice(from, entrypoint.indexOf('\n}\n', from) + 3);
const path = process.env.PATH || '';
const given = (env: Record<string, string>) =>
  execFileSync('bash', ['-uc', `${fn}\nconsole_no_proxy`], { env: { PATH: path, ...env } as unknown as NodeJS.ProcessEnv }).toString().trim();

test.each([[{}, '127.0.0.1'], [{ NO_PROXY: 'a.example' }, 'a.example,127.0.0.1'], [{ no_proxy: 'b.example', NO_PROXY: 'a.example' }, 'b.example,127.0.0.1'], [{ NO_PROXY: '*' }, '*']])(
  '%j becomes %s', (env, want) => { expect(given(env as Record<string, string>)).toBe(want); });

test('the console is started with it, in both spellings', () => {
  const start = entrypoint.slice(from, entrypoint.indexOf('exec node server.js', from));
  expect(start).toContain('NO_PROXY="$(console_no_proxy)"\n  export NO_PROXY no_proxy="$NO_PROXY"');
});

describe('with a proxy', () => {
  let own: http.Server; let proxy: http.Server;
  const at = (s: http.Server) => `http://127.0.0.1:${(s.address() as AddressInfo).port}`;
  beforeAll(async () => {
    own = http.createServer((_q, r) => { r.end('own'); });
    proxy = http.createServer((_q, r) => { r.end('proxy'); });
    proxy.on('connect', (_q, s) => { s.end('HTTP/1.1 502 proxy\r\n\r\n'); });
    for (const s of [own, proxy]) await new Promise<void>((r) => { s.listen(0, '127.0.0.1', r); });
  });
  afterAll(() => { for (const s of [own, proxy]) { s.closeAllConnections(); s.close(); } });
  const asked = (none: Record<string, string>) => new Promise<string>((done) => {
    const env = { PATH: path, NODE_USE_ENV_PROXY: '1', HTTP_PROXY: at(proxy), HTTPS_PROXY: at(proxy), ...none } as unknown as NodeJS.ProcessEnv;
    execFile(process.execPath, ['-e', `fetch('${at(own)}').then((r) => r.text()).then(console.log, () => console.log('failed'))`], { env }, (_e, out) => done(out.trim()));
  });

  test('its own address is asked directly', async () => {
    expect(await asked({})).not.toBe('own');                    // else this Node takes no proxy, and the rest says nothing
    for (const env of [{}, { NO_PROXY: 'a.example' }, { NO_PROXY: '*' }] as Record<string, string>[]) {
      const none = given(env);
      expect([env, await asked({ NO_PROXY: none, no_proxy: none })]).toEqual([env, 'own']);
    }
  });
});
