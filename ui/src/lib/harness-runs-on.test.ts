/** @jest-environment jsdom */
// Which key a task on a harness runs a model through is the server's answer, read again once a key has changed.
import { dropModelCatalog, fetchModelCatalog, modelRunsOn, oobModels, oobById } from './harness';

const doc = (provider?: string) => ({ ok: true, status: 200, json: async () => ({ backends: { claude: { default: 'a', models: [
  { id: 'a', available: true, ...(provider ? { runs_on: { provider } } : {}) }, { id: 'b', available: true, runs_on: {} }, { id: 'c', available: false }] } } }) });
const serve = (f: () => unknown) => { globalThis.fetch = jest.fn(async () => f()) as unknown as typeof fetch; };

beforeEach(() => dropModelCatalog());

test('the server\'s answer by harness; nothing before it is read, nor for a model it names no key for', async () => {
  serve(() => doc('vercel'));
  expect(modelRunsOn('claude', 'a')).toBe('');
  await fetchModelCatalog();
  expect([modelRunsOn('claude', 'a'), modelRunsOn('claude', 'b'), modelRunsOn('claude', 'c'), modelRunsOn('codex', 'a'), modelRunsOn(null, 'a')])
    .toEqual(['vercel', '', '', '', '']);
  expect(oobModels(oobById('claude-code'))).toEqual(['a', 'b', 'c']);
});

test('after a key change it is read again', async () => {
  serve(() => doc('vercel'));
  await fetchModelCatalog();
  serve(() => doc('anthropic'));
  await fetchModelCatalog();
  expect(modelRunsOn('claude', 'a')).toBe('vercel');            // once per tab, until a key changes
  dropModelCatalog();
  expect(modelRunsOn('claude', 'a')).toBe('');
  await fetchModelCatalog();
  expect(modelRunsOn('claude', 'a')).toBe('anthropic');
});

test('a read under way when a key changes is not kept, and whoever waits for it gets the new one', async () => {
  let land: (v: unknown) => void = () => {};
  serve(() => new Promise((r) => { land = r; }));
  const early = fetchModelCatalog();
  await Promise.resolve();
  dropModelCatalog();
  serve(() => doc('anthropic'));
  land(doc('vercel'));
  expect((await early).claude.runsOn).toEqual({ a: 'anthropic' });
  expect(modelRunsOn('claude', 'a')).toBe('anthropic');
});
