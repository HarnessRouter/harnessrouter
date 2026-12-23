/** @jest-environment jsdom */
// GPT-Live only speaks and listens, so the sheet asks for the model it thinks with right under it:
// the first one offered until another is chosen, sent with the build; no other model has the choice.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/navigation', () => ({ useRouter: () => ({ prefetch: jest.fn(), push: jest.fn(), replace: jest.fn() }) }));
jest.mock('@/lib/harness', () => ({
  modelStorageNote: () => '', modelRunsOn: (b: string, m: string) => mockRunsOn(b, m), modelRunsOnAll: (bs: string[], m: string) => mockRunsOnAll(bs, m),
  isVoiceBase: (id: string) => id === 'realtime', basesDoc: async () => ({ voiceCalls: { transport: 'websocket' } }),
  createCustom: jest.fn(), listCustom: jest.fn(async () => []),
  offeredOob: () => [{ id: 'realtime', name: 'Realtime Harness' }],
  modelsNeeding: () => [],
  modelBrains: (_b: string, x: string) => (x === 'gpt-live-1.2' ? [{ id: 'brain-a', label: 'brain-a' }, { id: 'brain-b', label: 'Brain B' }] : []),
  oobById: (id: string) => ({ id, backend: id }),
  oobDefaultModel: () => 'gpt-realtime-2.1',
  useBasesRead: () => ({ value: { 'claude-code': { takesSkills: true, backend: 'claude' }, qoder: {} }, failed: false, retry: () => {} }),
  useModelCatalogRead: () => ({ value: { models: ['gpt-realtime-2.1'] }, failed: false, retry: () => {} }),
}));
const mockRunsOn = jest.fn((_backend: string, _model: string) => '');
const mockRunsOnAll = jest.fn((_backends: string[], _model: string) => '');
jest.mock('@/lib/providers', () => ({ providerName: (id?: string) => id || '', useModelProviders: () => ({ state: 'ready' }) }));
jest.mock('@/components/HarnessLogo', () => ({ harnessLogoSrc: () => '' }));
jest.mock('./Sheet', () => ({ Sheet: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
jest.mock('./toast', () => ({ toast: jest.fn() }));
jest.mock('./start/art', () => ({ nwArt: () => '' }));
jest.mock('./start/open', () => ({ openNewSetup: jest.fn() }));
jest.mock('./start/build', () => ({ startBuild: jest.fn(() => ({ key: 'bk1' })) }));
jest.mock('./start/demos', () => ({
  DEMOS: [], baseName: (id: string) => (id === 'qoder' ? 'Qoder Cloud Agent' : id === 'realtime' ? 'Realtime Harness' : 'Claude Code'), defaultBase: () => 'claude-code',
  defaultModelOf: () => 'gpt-realtime-2.1', demoPick: () => ({ base: 'claude-code', model: 'gpt-realtime-2.1' }), runnableModels: () => ['gpt-realtime-2.1', 'gpt-live-1.2'],
}));
jest.mock('./start/Handoff', () => ({ Handoff: () => null }));

import { startBuild } from './start/build';
import { NewSetup } from './NewSetup';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
const btn = (l: string) => Array.from(el.querySelectorAll<HTMLButtonElement>('.nw-pk')).find((b) => b.querySelector('span')?.textContent === l) || null;
const pick = async (l: string, v: string) => {
  await act(async () => { btn(l)!.click(); });
  const row = Array.from(el.querySelectorAll<HTMLButtonElement>('[role="listbox"] [role="option"]')).find((r) => r.querySelector('b')?.textContent === v);
  expect(row).toBeDefined();
  await act(async () => { row!.click(); });
};
async function flush() { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); }
async function open() {
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<NewSetup pre={{ job: 'Answer the phone for a small dental office' }} onClose={() => {}} />); });
  await flush();
}
const send = async () => { await act(async () => { (el.querySelector('#nwSend') as HTMLButtonElement).click(); }); await flush(); };
const asked = () => (startBuild as jest.Mock).mock.calls.map((c) => c[0]);
beforeEach(() => { (startBuild as jest.Mock).mockClear(); });
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('GPT-Live asks for its brain model right under it, on the first one, and the build takes the choice', async () => {
  await open();
  await pick('Agent harness', 'Realtime Harness');
  await pick('Model', 'gpt-realtime-2.1');
  expect(btn('Brain model')).toBeNull();
  await pick('Model', 'gpt-live-1.2');
  expect(Array.from(el.querySelectorAll('.nw-pk')).map((b) => b.querySelector('span')?.textContent)).toEqual(['Agent harness', 'Model', 'Brain model']);
  expect(btn('Brain model')!.querySelector('b')!.textContent).toBe('brain-a');
  await pick('Brain model', 'Brain B');
  expect(btn('Brain model')!.querySelector('b')!.textContent).toBe('Brain B');
  await send();
  expect(asked()[0]).toMatchObject({ base: 'realtime', model: 'gpt-live-1.2', brain: 'brain-b' });
});

test('another model sends no brain model', async () => {
  await open();
  await pick('Agent harness', 'Realtime Harness');
  await pick('Model', 'gpt-realtime-2.1');
  await send();
  expect(asked()[0]).not.toHaveProperty('brain');
});
