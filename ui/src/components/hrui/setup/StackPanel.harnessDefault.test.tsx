/** @jest-environment jsdom */
// A setup with no model of its own runs on its harness's default. The Agent stack's Model row names that default
// ("gpt-realtime-2.1 · default"), as the task's bar and Settings do in longer words, instead of "Harness default" alone.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/link', () => ({ __esModule: true, default: ({ children, ...p }: { children: React.ReactNode }) => <a {...p}>{children}</a> }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('./harnessMemories', () => ({ useHarnessMemories: () => null }));
jest.mock('@/lib/hfetch', () => ({
  harnessFetch: jest.fn(async (url: string) => {
    if (/\/v1\/models$/.test(url)) {
      return { ok: true, status: 200, json: async () => ({ backends: { realtime: { default: 'gpt-realtime-2.1', models: [{ id: 'gpt-realtime-2.1' }, { id: 'gemini-3.8-live' }] } } }) };
    }
    return { ok: false, status: 503, json: async () => ({}) };
  }),
}));

import { StackPanel } from './parts';
import type { SetupRow } from '../setups';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const row = (defaultModel: string) => {
  const { rowOf } = jest.requireActual('../setups') as typeof import('../setups');
  return rowOf({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel, systemPrompt: '', mcpServers: [], skills: [], createdAt: 1 } as never,
    'Realtime Harness', [], false) as SetupRow;
};
const modelRow = () => document.querySelector('.zr[data-zone="mdl"] .zr-v')!.textContent;
let root: Root; let el: HTMLElement;
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

test('the Model row names the harness default for a setup with no model of its own, and the setup’s own model otherwise', async () => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<StackPanel r={row('')} off={false} onToggle={() => {}} />); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  expect(modelRow()).toBe('gpt-realtime-2.1 · default');
  // a setup's own model, and an open task's, still come first
  await act(async () => { root.render(<StackPanel r={row('gemini-3.8-live')} off={false} onToggle={() => {}} />); });
  expect(modelRow()).toBe('gemini-3.8-live');
  await act(async () => { root.render(<StackPanel r={row('')} off={false} onToggle={() => {}} taskModel="gemini-3.8-live" />); });
  expect(modelRow()).toBe('gemini-3.8-live');
});
