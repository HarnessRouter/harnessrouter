/** @jest-environment jsdom */
// The storage sentence of a model comes from the server's catalog as it is written there; nothing here writes one.
import { fetchModelCatalog, modelStorageNote } from './harness';

test('the server’s sentence, by harness and with no harness chosen, and nothing for a model without one', async () => {
  globalThis.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({ backends: {
    claude: { default: 'b', models: [{ id: 'a', available: true, storage_note: 'Kept a while.' }, { id: 'b', available: true }, { id: 'c', available: true, storage_note: 7 }] },
    codex: { default: 'd', models: [{ id: 'd', available: true }] } } }) })) as unknown as typeof fetch;
  expect(modelStorageNote('claude', 'a')).toBe('');
  await fetchModelCatalog();
  expect(modelStorageNote('claude', 'a')).toBe('Kept a while.');
  expect(modelStorageNote(null, 'a')).toBe('Kept a while.');
  expect([modelStorageNote('codex', 'a'), modelStorageNote('claude', 'b'), modelStorageNote('claude', 'c'), modelStorageNote('claude', '')]).toEqual(['', '', '', '']);
});
