/** @jest-environment node */
// A console relay whose service was not reached answers one plain sentence and names nothing behind it; the reason goes
// to the server's log (the 502 body used to name the service and carry the fetch error's text, which can hold its
// address). The console keeps the 502.
import { readFileSync } from 'fs';
import { join } from 'path';
import { RETRY_AFTER_S, UNAVAILABLE_SENTENCE, reasonOf, relayUnavailable, unavailableLogLine } from './relay-unavailable';

const GATEWAY_URL = 'http://harness-gateway.private.example:8080/v1/responses';

function fetchFailed(): Error {
  // undici's shape: TypeError('fetch failed') whose cause carries the socket's code and words
  const cause = Object.assign(new Error(`connect ECONNREFUSED ${GATEWAY_URL}`), { name: 'SocketError', code: 'ECONNREFUSED' });
  return new TypeError('fetch failed', { cause });
}

test('the caller gets a plain 502 with Retry-After and no-store, and nothing about the service or the error', async () => {
  const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
  const res = relayUnavailable('harness', 'POST', ['v1', 'responses'], fetchFailed());
  expect(res.status).toBe(502);
  expect(res.headers.get('retry-after')).toBe(String(RETRY_AFTER_S));
  expect(res.headers.get('cache-control')).toBe('no-store');
  expect(res.headers.get('content-type')).toBe('application/json');
  const text = await res.text();
  expect(JSON.parse(text)).toEqual({ detail: UNAVAILABLE_SENTENCE });
  for (const word of ['engine', 'workflow', 'gateway', 'harness', 'private.example', '8080', 'ECONNREFUSED', 'fetch failed', 'unreachable']) {
    expect(text.toLowerCase()).not.toContain(word.toLowerCase());
  }
  spy.mockRestore();
});

test('the relay keeps its own headers, and the answer still says JSON and no-store', () => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  const res = relayUnavailable('harness', 'GET', ['v1', 'x'], new Error('x'),
    { headers: { 'x-content-type-options': 'nosniff', 'content-type': 'text/html', 'cache-control': 'max-age=60' } });
  expect(res.headers.get('x-content-type-options')).toBe('nosniff');
  expect(res.headers.get('content-type')).toBe('application/json');
  expect(res.headers.get('cache-control')).toBe('no-store');
  jest.restoreAllMocks();
});

test('the server log keeps the relay, method, path, the time it took and the whole reason, cause included', () => {
  const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
  relayUnavailable('harness', 'POST', ['v1', 'responses'], fetchFailed(), { afterS: 781.24 });
  expect(spy).toHaveBeenCalledTimes(1);
  const line = String(spy.mock.calls[0][0]);
  expect(line).toContain('[relay] harness POST /v1/responses: the service was not reached after 781.2 s');
  expect(line).toContain('TypeError fetch failed');
  expect(line).toContain('SocketError ECONNREFUSED');
  spy.mockRestore();
});

test('reasonOf reads a plain string, an error without a cause, and stops at three causes', () => {
  expect(reasonOf('boom')).toBe('boom');
  expect(reasonOf(new Error('terminated'))).toBe('Error terminated');
  let deep: Error = new Error('e4');
  for (const m of ['e3', 'e2', 'e1']) deep = new Error(m, { cause: deep });
  expect(reasonOf(deep)).toBe('Error e1 <- Error e2 <- Error e3');
  expect(reasonOf(new Error('x'.repeat(500))).length).toBeLessThanOrEqual(300);
});

test('the log line is built from the path segments alone, never a query', () => {
  expect(unavailableLogLine('engine', 'GET', ['v1', 'auth', 'me'], new Error('x'))).toBe(
    '[relay] engine GET /v1/auth/me: the service was not reached (Error x)');
});

test.each(['engine', 'harness'])('the %s relay answers through relayUnavailable and names no service in an error', (relay) => {
  const src = readFileSync(join(__dirname, '..', 'app', 'api', relay, '[...path]', relay === 'harness' ? 'proxy.ts' : 'route.ts'), 'utf8');
  expect(src).toContain(`relayUnavailable('${relay}', req.method, path || [], e`);
  expect(src).not.toMatch(/unreachable: \$\{/);
  expect(src).not.toMatch(/detail: `/);
});
