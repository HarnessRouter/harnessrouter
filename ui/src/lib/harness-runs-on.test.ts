/** @jest-environment jsdom */
// Which key a task on a harness runs a model through is the server's answer, read again once a key has changed.
import { dropModelCatalog, fetchModelCatalog, modelRunsOn, modelRunsOnAll, oobModels, oobById } from './harness';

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

test('one key for several harnesses is named only when they all run the model through it', async () => {
  const row = (provider?: string, available = true) => ({ id: 'm', available, ...(provider ? { runs_on: { provider } } : {}) });
  serve(() => ({ ok: true, status: 200, json: async () => ({ backends: Object.fromEntries(Object.entries({
    claude: row('vercel'), codex: row('vercel'), pi: row('openrouter'), goose: row(), aider: row(undefined, false),
  }).map(([b, m]) => [b, { default: 'm', models: [m] }])) }) }));
  expect(modelRunsOnAll(['claude', 'codex'], 'm')).toBe('');              // not read yet
  await fetchModelCatalog();
  expect(modelRunsOnAll(['claude', 'codex'], 'm')).toBe('vercel');
  expect(modelRunsOnAll(['claude', 'pi'], 'm')).toBe('');                 // two harnesses, two keys
  expect(modelRunsOnAll(['claude', 'goose'], 'm')).toBe('');              // one does not say
  expect(modelRunsOnAll(['claude', 'aider'], 'm')).toBe('vercel');        // one that cannot run it does not count
  expect(modelRunsOnAll([], 'm')).toBe('');
});
