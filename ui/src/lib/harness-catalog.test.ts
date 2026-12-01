/** @jest-environment jsdom */
// The harnesses a person can pick and the models each one runs are the server's (Richard 10-19: no
// fallbacks): before the catalog lands the console's copy of it (held to the gateway's catalog by the
// gateway's own tests) is drawn, but nothing in it can be sent until the server says a provider serves
// it; and a setup saved with no model of its own keeps none.

jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/auth', () => ({ getSession: () => ({ orgId: 'org.a', member: { email: 'ana@example.com' } }) }));
jest.mock('@/lib/workspace', () => ({ workspaceHeaders: () => ({}), appendWorkspaceQuery: () => {} }));

import { harnessFetch } from '@/lib/hfetch';

const hf = harnessFetch as jest.MockedFunction<typeof harnessFetch>;
const json = (b: unknown, status = 200) => ({ ok: status < 400, status, json: async () => b, headers: new Headers({ 'content-type': 'application/json' }) }) as unknown as Response;
const MODELS = { backends: { hermes: { default: 'gpt-5.4', models: [{ id: 'gpt-5.4' }, { id: 'glm-5.3', available: false }] } } };
const BASES = { bases: [{ id: 'hermes', label: 'Hermes', backend: 'hermes', models: [] }] };

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
// each test gets the module fresh (its catalog and bases are cached for the tab), with the React it uses
type R = typeof import('react');
type RD = typeof import('react-dom/client');
let React!: R;
let RDC!: RD;
function fresh() {
  let mod!: typeof import('./harness');
  jest.isolateModules(() => {
    mod = jest.requireActual('./harness');
    React = jest.requireActual('react');
    RDC = jest.requireActual('react-dom/client');
  });
  return mod;
}
const act = (f: () => unknown) => React.act(f as () => Promise<void>);
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };

beforeEach(() => { hf.mockReset(); jest.useFakeTimers({ doNotFake: ['queueMicrotask', 'nextTick'] }); });
afterEach(() => { jest.useRealTimers(); });

test('before the catalog lands the placeholder copy is drawn, and none of it can run yet', () => {
  const h = fresh();
  const hermes = h.oobById('hermes');
  expect(h.oobModels(hermes)).toEqual(hermes?.models);
  expect(h.oobDefaultModel(hermes)).toBe(hermes?.defaultModel);
  expect(h.modelAvailability('hermes', 'gpt-5.4')).toBe('unknown');
  expect(h.modelAvailable('hermes', 'gpt-5.4')).toBe(false);
});

test('once it lands, the models and the default are the server\'s', async () => {
  const h = fresh();
  hf.mockResolvedValueOnce(json(MODELS));
  await h.fetchModelCatalog();
  const hermes = h.oobById('hermes');
  expect(h.oobModels(hermes)).toEqual(['gpt-5.4', 'glm-5.3']);
  expect(h.oobDefaultModel(hermes)).toBe('gpt-5.4');
  expect(h.modelAvailability('hermes', 'glm-5.3')).toBe('no');
});

test('no harness is offered until the server lists it, and only the ones it lists', () => {
  const h = fresh();
  expect(h.offeredOob(null)).toEqual([]);
  expect(h.offeredOob({}).length).toBe(0);
  const one = h.offeredOob({ hermes: BASES.bases[0] as unknown as import('./harness').BaseInfo });
  expect(one.map((o) => o.id)).toEqual(['hermes']);
});

test('a base the server says this instance has not installed is not offered', () => {
  const h = fresh();
  const base = (id: string, status?: string) => ({ id, label: id, backend: id, models: [], ...(status ? { status } : {}) }) as unknown as import('./harness').BaseInfo;
  const offered = h.offeredOob({ hermes: base('hermes', 'ready'), roder: base('roder', 'not_installed') });
  expect(offered.map((o) => o.id)).toEqual(['hermes']);
  // the same base, installed, is offered
  expect(h.offeredOob({ roder: base('roder', 'ready') }).map((o) => o.id)).toEqual(['roder']);
});

test('a harness saved with no model of its own keeps none, whatever the catalog says', async () => {
  const h = fresh();
  hf.mockResolvedValueOnce(json(MODELS));
  await h.fetchModelCatalog();
  hf.mockResolvedValueOnce(json({ id: 'chrn_1', name: 'Support', base: 'hermes', default_model: '' }));
  await h.createCustom({ name: 'Support', base: 'hermes', defaultModel: '' });
  const body = JSON.parse(String((hf.mock.calls[1][1] as RequestInit).body));
  expect(JSON.stringify(body)).toContain('"default_model":""');
});

test('a catalog that cannot be read is failed (after its retries), and Try again reads it again', async () => {
  const h = fresh();
  hf.mockImplementation(async () => json({ detail: 'down' }, 502));
  let got: import('./harness').Read<import('./harness').ModelCatalog> | null = null;
  const Probe = () => { got = h.useModelCatalogRead(); return null; };
  const root = RDC.createRoot(document.createElement('div'));
  await act(async () => { root.render(React.createElement(Probe)); });
  for (let i = 0; i < 4; i++) { await act(async () => { jest.advanceTimersByTime(6000); }); await flush(); }
  expect(got!.value).toBeNull();
  expect(got!.failed).toBe(true);
  // it answers now: Try again
  hf.mockImplementation(async () => json(MODELS));
  await act(async () => { got!.retry(); });
  await flush();
  expect(got!.failed).toBe(false);
  expect(got!.value?.hermes.default).toBe('gpt-5.4');
  act(() => root.unmount());
});

test('bases that cannot be read are failed (after their retries), never the console\'s own list', async () => {
  const h = fresh();
  hf.mockImplementation(async () => json({ detail: 'down' }, 503));
  let got: import('./harness').Read<Record<string, import('./harness').BaseInfo>> | null = null;
  const Probe = () => { got = h.useBasesRead(); return null; };
  const root = RDC.createRoot(document.createElement('div'));
  await act(async () => { root.render(React.createElement(Probe)); });
  for (let i = 0; i < 3; i++) { await act(async () => { jest.advanceTimersByTime(3000); }); await flush(); }
  expect(got!.value).toBeNull();
  expect(got!.failed).toBe(true);
  expect(h.offeredOob(got!.value)).toEqual([]);
  act(() => root.unmount());
});

test('a harness list answer without the list is a failed read, never "no harnesses"', async () => {
  const h = fresh();
  hf.mockResolvedValueOnce(json({ detail: 'ok' }));
  await expect(h.listCustom()).rejects.toThrow('Your harnesses could not be read just now.');
  hf.mockResolvedValueOnce(json({ harnesses: [] }));
  await expect(h.listCustom()).resolves.toEqual([]);
});

// A call's voice (Richard 12-01): a model that speaks lists its voices in the catalog, each model its own vendor's,
// and a call's voice cascades from its model: the one chosen where the model has it, else the setup's, else the
// model's default. Nothing is offered before the server lists them.
test('a realtime model’s voices are the server’s, by model, and none before the catalog lands', async () => {
  const h = fresh();
  expect(h.modelVoices('realtime', 'gemini-3.8-live')).toEqual([]);
  hf.mockResolvedValueOnce(json({ backends: { realtime: { default: 'gpt-realtime-2.1', models: [
    { id: 'gpt-realtime-2.1', voices: [{ id: 'marin', label: 'Marin', default: true }, { id: 'cedar', label: 'Cedar' }] },
    { id: 'gemini-3.8-live', voices: [{ id: 'Puck', label: 'Puck', default: true }, { id: 'Kore' }, { label: 'no id' }] },
  ] }, hermes: MODELS.backends.hermes } }));
  await h.fetchModelCatalog();
  expect(h.modelVoices('realtime', 'gpt-realtime-2.1').map((v) => v.id)).toEqual(['marin', 'cedar']);
  expect(h.modelVoices('realtime', 'gemini-3.8-live')).toEqual([
    { id: 'Puck', label: 'Puck', default: true }, { id: 'Kore', label: 'Kore', default: false }]);
  expect(h.modelVoices('hermes', 'gpt-5.4')).toEqual([]);                 // a model that does not speak has none
});

test('a call’s voice: the one chosen where the model has it, else the setup’s, else the model’s default', () => {
  const h = fresh();
  const vs = [{ id: 'marin', label: 'Marin', default: true }, { id: 'cedar', label: 'Cedar', default: false }];
  expect(h.voiceFor(vs, 'Cedar')?.id).toBe('cedar');
  expect(h.voiceFor(vs, '', 'cedar')?.id).toBe('cedar');
  expect(h.voiceFor(vs, 'Kore', 'Puck')?.id).toBe('marin');              // another model's voices: this one's default
  expect(h.voiceFor([], 'cedar')).toBeNull();
  expect(h.voiceLabel('marin')).toBe('Marin');
});

test('a setup’s voice is sent when it has one, and left out when the model’s default is meant', async () => {
  const h = fresh();
  hf.mockResolvedValue(json({ id: 'chrn_v' }));
  await h.saveCustom({ id: 'chrn_v', name: 'Front desk', base: 'realtime', voice: 'Kore' } as never);
  expect(JSON.parse(String((hf.mock.calls[0][1] as RequestInit).body)).voice).toBe('Kore');
  await h.saveCustom({ id: 'chrn_v', name: 'Front desk', base: 'realtime', voice: '' } as never);
  expect(JSON.parse(String((hf.mock.calls[1][1] as RequestInit).body))).not.toHaveProperty('voice');
});
