/** @jest-environment jsdom */
// A voice model with no key for it is a row that says which key to add and leads there, on the names the server gives.
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { NeedsKeyRows, addKey, needsKeyLine } from './NeedsKey';
import { fetchModelCatalog, modelsNeeding } from '@/lib/harness';

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

test('a voice model without a key says which key to add, and only it', async () => {
  global.fetch = jest.fn(async () => ({ ok: true, status: 200, headers: new Headers(), json: async () => ({ backends: { realtime: { default: 'gpt-realtime-2.1', models: [
    { id: 'gpt-realtime-2.1', available: false, needs: 'azure-foundry' }, { id: 'gemini-3.8-live', available: true, needs: 'google' },
    { id: 'gpt-live-1.2', available: false, needs: 'azure-foundry' }, { id: 'odd', available: false, needs: 7 }] } } }) })) as never;
  await fetchModelCatalog();
  expect(modelsNeeding('realtime')).toEqual([{ id: 'gpt-realtime-2.1', provider: 'azure-foundry' }, { id: 'gpt-live-1.2', provider: 'azure-foundry' }]);
  expect(modelsNeeding('codex')).toEqual([]);
  const el = document.createElement('div');
  await act(async () => createRoot(el).render(<NeedsKeyRows backend="realtime" q="live" />));
  const rows = [...el.querySelectorAll('a')];
  expect(rows.map((a) => [a.getAttribute('href'), a.textContent])).toEqual([['/byok', 'gpt-live-1.2Add an Azure OpenAI key']]);
  await act(async () => createRoot(el).render(needsKeyLine('realtime', 'gpt-live-1.2')));
  expect(el.textContent).toBe('Add an Azure OpenAI key to use gpt-live-1.2.');
  expect(needsKeyLine('realtime', 'gemini-3.8-live')).toBeNull();
  expect(addKey('google')).toBe('Add a Google AI key');
});
