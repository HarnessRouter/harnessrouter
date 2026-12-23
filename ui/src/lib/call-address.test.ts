/** @jest-environment node */
// A placed call's answer: the gateway says a path on the API's own address when this instance names none for calls, and
// the console completes it, so an app that places a call gets an address it can open.
import { placesCall, withCallAddress } from './call-address';

const PATH = '/v1/realtime/connect';
const placed = (url: unknown = PATH) => JSON.stringify({ call_id: 'hrrt_1', connect: { transport: 'websocket', url, token: 't' }, connect_url: url });
const whole = (headers: Record<string, string>, configured = '', url: unknown = PATH) => {
  const out = JSON.parse(withCallAddress(placed(url), new Headers(headers), configured));
  expect(out).toMatchObject({ call_id: 'hrrt_1', connect: { transport: 'websocket', token: 't' } });
  expect(out.connect_url).toBe(out.connect.url);
  return out.connect.url;
};

test('the address is the one the request came in on', () => {
  expect(whole({ host: 'c.example', 'x-forwarded-proto': 'https' })).toBe('wss://c.example/api/harness/v1/realtime/connect');
  expect(whole({ host: 'c.example', 'x-forwarded-proto': 'https, http' })).toBe('wss://c.example/api/harness/v1/realtime/connect');
  expect(whole({ host: 'localhost:3000' })).toBe('ws://localhost:3000/api/harness/v1/realtime/connect');
  expect(whole({ host: '127.0.0.1:3000', 'x-forwarded-proto': 'http' })).toBe('ws://127.0.0.1:3000/api/harness/v1/realtime/connect');
  expect(whole({ host: 'c.example:8443', 'x-forwarded-proto': 'https' })).toBe('wss://c.example:8443/api/harness/v1/realtime/connect');
  expect(whole({ host: '[::1]:3000' })).toBe('ws://[::1]:3000/api/harness/v1/realtime/connect');
});

test('an address someone set wins over the one the request came in on', () => {
  const seen = { host: 'made-up.example', 'x-forwarded-proto': 'https' };
  expect(whole(seen, '', 'wss://voice.example/v1/realtime/connect')).toBe('wss://voice.example/v1/realtime/connect');
  expect(whole(seen, 'https://api.example/api/harness/')).toBe('wss://api.example/api/harness/v1/realtime/connect');
});

test('a host or a scheme that is not plainly one leaves the path', () => {
  for (const host of ['', 'a@b.example', 'c.example/x', 'c.example?x', 'c.example#x', 'c.example\\x', 'c example', 'c.example:', 'c.example:99999', 'c.example:3000:1',
    '[::1', '[zz]', '-c.example', `${'a'.repeat(256)}`]) {
    expect(whole({ host, 'x-forwarded-proto': 'https' })).toBe(PATH);
  }
  for (const proto of ['', 'ftp', 'javascript', 'https:']) expect(whole({ host: 'c.example', 'x-forwarded-proto': proto })).toBe(PATH);
  expect(whole({ host: 'c.example', 'x-forwarded-host': 'other.example', 'x-forwarded-proto': 'https' })).toContain('//c.example/');
});

test('a proxy that does not say https leaves the path, and so does plain http off this machine', () => {
  for (const host of ['c.example', '192.168.1.5:3000', 'localhost.c.example', '127.0.0.1.c.example']) {
    expect(whole({ host })).toBe(PATH);
    expect(whole({ host, 'x-forwarded-proto': 'http' })).toBe(PATH);      // what the server fills in by itself
  }
});

test('any other answer stays byte for byte', () => {
  const h = new Headers({ host: 'c.example', 'x-forwarded-proto': 'https' });
  for (const text of ['', 'not json', 'null', '[1]', '{ "connect": null }', '{ "connect": { "url": "/v1/other" } }', placed('wss://v.example/v1/realtime/connect')]) {
    expect(withCallAddress(text, h, '')).toBe(text);
  }
});

test('only the request that places a call', () => {
  expect(placesCall('POST', ['v1', 'harnesses', 'chrn_1', 'realtime', 'sessions'])).toBe(true);
  expect(placesCall('GET', ['v1', 'harnesses', 'chrn_1', 'realtime', 'sessions'])).toBe(false);
  expect(placesCall('POST', ['v1', 'responses'])).toBe(false);
  expect(placesCall('POST', ['v1', 'harnesses', 'chrn_1', 'realtime', 'sessions', 'x'])).toBe(false);
});
