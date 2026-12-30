// This instance's version and the latest released one: newer only when the repository's Latest release is above this
// build, asked of GitHub once in six hours, and never made up when GitHub does not answer.
export {};
const originalFetch = global.fetch;
const originalVersion = process.env.HR_VERSION;
let route: typeof import('./route');
beforeEach(() => { jest.resetModules(); jest.useFakeTimers(); route = require('./route'); global.fetch = jest.fn(); process.env.HR_VERSION = '0.47.12'; });
afterEach(() => { jest.useRealTimers(); });
afterAll(() => {
  global.fetch = originalFetch;
  if (originalVersion === undefined) delete process.env.HR_VERSION; else process.env.HR_VERSION = originalVersion;
});

const github = (tag: unknown, status = 200) => (fetch as jest.Mock).mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ tag_name: tag }), { status })));
const ask = async () => (await route.GET()).json();

test.each([['v0.47.13', '0.47.13'], ['v0.48.0', '0.48.0'], ['v1.0.0', '1.0.0'], ['v0.47.100', '0.47.100']])('%s is newer than 0.47.12', async (tag, latest) => {
  github(tag);
  expect(await ask()).toEqual({ current: '0.47.12', latest, newer: true });
});

test.each([['v0.47.12', '0.47.12'], ['v0.47.9', '0.47.9'], ['v0.46.99', '0.46.99'], ['v0.48.0-rc.1', null], ['nightly', null], [undefined, null]])('%s is nothing to upgrade to', async (tag, latest) => {
  github(tag);
  expect(await ask()).toEqual({ current: '0.47.12', latest, newer: false });
});

test.each([['dev', 'dev'], ['0.48.0-rc.1', '0.48.0-rc.1'], ['', 'dev']])('a build that is not a released version (%s) asks nothing', async (v, current) => {
  process.env.HR_VERSION = v;
  github('v9.9.9');
  expect(await ask()).toEqual({ current, latest: null, newer: false });
  expect(fetch).not.toHaveBeenCalled();
});

test('asked once in six hours, and nothing about this instance goes along', async () => {
  github('v0.47.13');
  await ask();
  jest.advanceTimersByTime(5 * 60 * 60 * 1000);
  expect(await ask()).toEqual({ current: '0.47.12', latest: '0.47.13', newer: true });
  expect(fetch).toHaveBeenCalledTimes(1);
  jest.advanceTimersByTime(2 * 60 * 60 * 1000);
  await ask();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(JSON.stringify((fetch as jest.Mock).mock.calls)).not.toContain('0.47.12');
});

test('GitHub down or refusing: no version, asked again after ten minutes', async () => {
  (fetch as jest.Mock).mockImplementation(() => Promise.reject(new TypeError('fetch failed')));
  expect(await ask()).toEqual({ current: '0.47.12', latest: null, newer: false });
  github('v0.47.13');
  expect(await ask()).toEqual({ current: '0.47.12', latest: null, newer: false });
  jest.advanceTimersByTime(11 * 60 * 1000);
  expect(await ask()).toEqual({ current: '0.47.12', latest: '0.47.13', newer: true });
});
