/** @jest-environment jsdom */
// The console's counts: listed names only, nothing before the notice was answered or while it is off, one report a minute.
export {};
const VIEW = { state: 'on', controlled_by: '', preview: false, install_id: 'x', next: {}, last: null };
let sent: { url: string; method: string; body: any }[];
let state: string;
let U: typeof import('./usage-data');
let track: typeof import('./analytics')['track'];

beforeEach(async () => {
  jest.useFakeTimers();
  jest.resetModules();
  sent = []; state = 'on';
  global.fetch = jest.fn(async (url: string, o: any = {}) => {
    if (o.method) sent.push({ url, method: o.method, body: JSON.parse(o.body) });
    if (o.method === 'PUT') state = JSON.parse(o.body).on ? 'on' : 'off';
    return { ok: true, json: async () => ({ ...VIEW, state }) };
  }) as any;
  U = await import('./usage-data');
  ({ track } = await import('./analytics'));
});
afterEach(() => { jest.useRealTimers(); });
const counts = () => sent.filter((x) => x.url.endsWith('/counts')).map((x) => x.body);

test('an address becomes a listed page, and an ID or a query in it is never kept', () => {
  expect(['/start', '/studio', '/studio/new', '/studio/chrn_1', '/shop/mario', '/memories/mem_1', '/byok', '/keys', '/profile', '/letter', '/acme/plan'].map(U.pageOf))
    .toEqual(['start', 'studio', 'new_harness', 'harness', 'kit', 'memory', 'providers', 'api_keys', 'settings', 'letter', 'other']);
});

test.each(['ask', 'off'])('nothing is counted or sent while the state is %s', async (s) => {
  state = s;
  await U.readUsage();
  U.countPage('/start'); U.countPage('/studio'); U.countAction('run_task'); track('harness_created', { surface: 'new_setup' });
  jest.advanceTimersByTime(180_000); U.report();
  expect(sent).toEqual([]);
});

test('counts are bundled, sent once a minute, and hold names and numbers only', async () => {
  await U.readUsage();
  U.countPage('/start'); U.countPage('/studio/chrn_secret'); U.countPage('/start'); U.countPage('/studio/chrn_other');
  track('task_started', { base: 'claude', model: 'my-private-model', workspace_id: 'ws_1' });
  track('task_started'); track('something_else', { text: 'Acme' });
  expect(counts()).toEqual([]);
  jest.advanceTimersByTime(60_000);
  expect(counts()).toEqual([{ page_steps: { start: { harness: 2 }, harness: { start: 1 } }, actions: { run_task: 2 },
    flows: { first_setup: { console_opened: 1 } } }]);
  jest.advanceTimersByTime(120_000);
  expect(counts()).toHaveLength(1);
});

test('what was counted goes with the page when it is left', async () => {
  await U.readUsage();
  U.countAction('share_task');
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
  document.dispatchEvent(new Event('visibilitychange'));
  expect(counts()[0].actions).toEqual({ share_task: 1 });
});

test('a flow counts each step once a time through, and begins again at its first step', async () => {
  await U.readUsage(); U.report(); sent = [];
  U.countStep('connect_provider', 'form_opened'); U.countStep('connect_provider', 'key_submitted'); U.countStep('connect_provider', 'key_submitted');
  U.countStep('connect_provider', 'form_opened'); U.countStep('connect_provider', 'key_submitted'); U.countStep('connect_provider', 'key_accepted');
  U.report();
  expect(counts()[0].flows).toEqual({ connect_provider: { form_opened: 2, key_submitted: 2, key_accepted: 1 } });
});

test('switching off stops the counting before the server is asked, and drops what was counted', async () => {
  await U.readUsage();
  U.countAction('run_task');
  const off = U.answerUsage(false);
  U.countAction('run_task');
  await off;
  jest.advanceTimersByTime(120_000);
  expect(counts()).toEqual([]);
});
