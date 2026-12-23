/** @jest-environment jsdom */
// New setup's agent harness list (audit 10-21: at 390 a long name was cut): a harness's name is its own
// element, whole (it wraps rather than being cut), with its logo beside it and nothing else in it. Auto
// leads the list and is chosen until a harness is (the server picks for the job). The voice base is in the list
// only where this instance takes calls, with what it is for in a few words.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/navigation', () => ({ useRouter: () => ({ prefetch: jest.fn(), push: jest.fn(), replace: jest.fn() }) }));
const mockVoice: { doc: unknown } = { doc: null };
jest.mock('@/lib/harness', () => ({
  modelStorageNote: () => '', modelRunsOn: (b: string, m: string) => mockRunsOn(b, m), modelRunsOnAll: (bs: string[], m: string) => mockRunsOnAll(bs, m),
  isVoiceBase: (id: string) => id === 'realtime', basesDoc: async () => ({ voiceCalls: mockVoice.doc }),
  createCustom: jest.fn(), listCustom: jest.fn(async () => []),
  offeredOob: () => [{ id: 'claude-code', name: 'Claude Code' }, { id: 'qoder', name: 'Qoder Cloud Agent' }, { id: 'realtime', name: 'Realtime Harness' }],
  oobById: (id: string) => ({ id }),
  oobDefaultModel: () => 'claude-sonnet',
  useBasesRead: () => ({ value: { 'claude-code': { takesSkills: true, backend: 'claude' }, qoder: {} }, failed: false, retry: () => {} }),
  useModelCatalogRead: () => ({ value: { models: ['claude-sonnet'] }, failed: false, retry: () => {} }),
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
  defaultModelOf: () => 'claude-sonnet', demoPick: () => ({ base: 'claude-code', model: 'claude-sonnet' }), runnableModels: () => ['claude-sonnet'],
}));
jest.mock('./start/Handoff', () => ({ Handoff: () => null }));

import { createCustom } from '@/lib/harness';
import { NewSetup } from './NewSetup';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
async function flush() { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); }
async function draw() {
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<NewSetup pre={{ job: '' }} onClose={() => {}} />); });
  await flush();
}
beforeEach(async () => {
  (createCustom as jest.Mock).mockReset();
  mockVoice.doc = null;
  await draw();
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('each harness: its name whole in its own element, and the one chosen marked', async () => {
  const opener = el.querySelector('button[aria-haspopup="listbox"]') as HTMLButtonElement;
  await act(async () => { opener.click(); });
  await flush();
  const opts = Array.from(document.querySelectorAll('[role="listbox"] [role="option"]')) as HTMLButtonElement[];
  expect(opts[0].textContent).toContain('Auto');
  expect(opts.slice(1).map((o) => o.querySelector('.dd-hn')?.textContent)).toEqual(['Claude Code', 'Qoder Cloud Agent']);
  expect(opts.map((o) => o.getAttribute('aria-selected'))).toEqual(['true', 'false', 'false']);
  expect(document.querySelector('[role="listbox"] .h-pre')).toBeNull();
});

test('the model menu asks which key serves each model on the harness chosen, not instance-wide', async () => {
  const [hOpener] = Array.from(el.querySelectorAll('button[aria-haspopup="listbox"]')) as HTMLButtonElement[];
  await act(async () => { hOpener.click(); });
  await flush();
  const cc = Array.from(document.querySelectorAll('[role="listbox"] [role="option"]')).find((o) => o.textContent?.includes('Claude Code')) as HTMLButtonElement;
  await act(async () => { cc.click(); });
  await flush();
  mockRunsOn.mockClear();
  const mOpener = Array.from(el.querySelectorAll('button[aria-haspopup="listbox"]'))[1] as HTMLButtonElement;
  await act(async () => { mOpener.click(); });
  await flush();
  expect(document.querySelector('[role="listbox"]')?.getAttribute('aria-label')).toBe('Model');
  expect(mockRunsOn).toHaveBeenCalledWith('claude', 'claude-sonnet');
});

test('on Auto a model names a key only when every harness Auto may pick runs it through the same one', async () => {
  const row = async () => {
    const opener = Array.from(el.querySelectorAll('button[aria-haspopup="listbox"]'))[1] as HTMLButtonElement;
    await act(async () => { opener.click(); });
    await flush();
    const text = Array.from(document.querySelectorAll('[role="listbox"] [role="option"]')).find((o) => o.textContent?.includes('claude-sonnet'))?.textContent;
    await act(async () => { opener.click(); });
    return text;
  };
  mockRunsOn.mockReturnValue('zai');            // what one harness alone runs it through is not the answer on Auto
  expect(await row()).toBe('claude-sonnet');
  expect(mockRunsOnAll.mock.calls[0][0]).toContain('claude');
  mockRunsOnAll.mockReturnValue('vercel');
  expect(await row()).toContain('your vercel key');
  mockRunsOn.mockReturnValue(''); mockRunsOnAll.mockReturnValue('');
});

test('the voice base is offered only where this instance takes calls, saying what it is for', async () => {
  const names = async () => {
    const opener = el.querySelector('button[aria-haspopup="listbox"]') as HTMLButtonElement;
    await act(async () => { opener.click(); });
    await flush();
    return Array.from(document.querySelectorAll('[role="listbox"] [role="option"]')).slice(1)
      .map((o) => [o.querySelector('.dd-hn')?.textContent, o.querySelector('small')?.textContent || '']);
  };
  expect((await names()).map(([n]) => n)).toEqual(['Claude Code', 'Qoder Cloud Agent']);
  act(() => root.unmount()); el.remove();
  mockVoice.doc = { transport: 'websocket' };
  await draw();
  expect(await names()).toEqual([['Claude Code', ''], ['Qoder Cloud Agent', ''], ['Realtime Harness', '']]);
});
