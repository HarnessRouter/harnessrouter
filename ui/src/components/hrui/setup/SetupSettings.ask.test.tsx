/** @jest-environment jsdom */
// Settings › Environment & limits › Allow asking user questions (UEP #944, the harness's askUser): a section of its
// own right above Limits, its switch on the title's row and what each state means under it, saved with the other settings. Shown only where
// the catalog says the agent harness can ask (GET /v1/bases takesInputRequests), never from a list kept here.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { BaseInfo, CustomHarness } from '@/lib/harness';

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock('next/link', () => ({ __esModule: true, default: ({ href, children, ...p }: { href: string; children: React.ReactNode }) => <a href={href} {...p}>{children}</a> }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  getCustom: jest.fn(), saveCustom: jest.fn(), getSkillFiles: jest.fn(), pluginSchemas: jest.fn(async () => []),
  getHarnessPlugs: jest.fn(async () => null), setHarnessPlugs: jest.fn(),
  useBases: jest.fn(), useModelCatalog: jest.fn(() => null), useRuntimeDefaults: jest.fn(() => null),
  useModelCatalogRead: jest.fn(() => ({ value: null, failed: false, retry: jest.fn() })),
  oobModels: jest.fn(() => []), oobDefaultModel: jest.fn(() => ''),
  modelAvailability: jest.fn(() => 'yes'),
  modelVoices: jest.fn(() => []),
}));
jest.mock('@/lib/plugs', () => ({ listPlugs: jest.fn(async () => ({ workspace: 'ws', plugs: [] })), plugAttachments: jest.fn() }));
jest.mock('@/lib/cloud-upload', () => ({ statusOne: jest.fn(async () => ({ uploaded: false })), listTargets: jest.fn(), addTarget: jest.fn(), uploadOne: jest.fn() }));
jest.mock('@/lib/environments', () => ({ listEnvironments: jest.fn(async () => []) }));
jest.mock('@/lib/providers', () => ({ useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('@/lib/workspace', () => ({
  ...jest.requireActual('@/lib/workspace'),
  useWorkspace: () => ({ current: { id: 'ws' }, defaultId: 'ws', loading: false }),
}));
jest.mock('@/components/HarnessLogo', () => ({ harnessLogoSrc: () => '' }));
jest.mock('@/components/HarnessEditors', () => ({ readSkillUpload: jest.fn() }));
jest.mock('../bricks', () => ({ partIcon: () => '<svg></svg>' }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Sheet', () => ({ ConfirmSheet: () => null, Sheet: ({ children }: { children: React.ReactNode }) => <div data-sheet="1">{children}</div>, SheetTop: () => null }));
jest.mock('../mcp/McpSheet', () => ({ McpSheet: () => null, authFor: jest.fn(), newMcpId: jest.fn() }));
jest.mock('../ext/AddPluginSheet', () => ({ AddPluginSheet: () => null }));
jest.mock('./SkillSheet', () => ({ SkillSheet: () => null, skillDraft: jest.fn(), skillFiles: jest.fn(), skillSlug: (s: string) => s, splitSkillMd: () => null }));
jest.mock('./settingsSheets', () => ({ DeleteSetupSheet: () => null, EnvPickSheet: () => null, PackageSheet: () => null, DuplicateSheet: () => null }));

import * as harness from '@/lib/harness';
import { rowOf } from '../setups';
import { SetupSettings } from './SetupSettings';
import { cfgOf } from './settingsModel';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const hx = harness as jest.Mocked<typeof harness>;

const ASKS = { id: 'claude-code', label: 'Claude Code', backend: 'claude', status: 'ready', systemPrompt: '', defaultModel: 'claude-sonnet-5.5',
  models: [], tools: [], builtinSkills: [], builtinSkillsEnumerable: false, takesInputRequests: true } as unknown as BaseInfo;
const setup = (o: Partial<CustomHarness> = {}) => ({
  id: 'chrn_a', name: 'Digest', base: 'claude-code', defaultModel: '', systemPrompt: 'Write it.', skills: [], plugins: [],
  mcpServers: [], createdAt: 1, ...o,
}) as unknown as CustomHarness;

let root: Root;
let el: HTMLElement;
beforeEach(() => {
  el = document.createElement('div');
  el.id = 'hrui';
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); jest.clearAllMocks(); });

const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); }); };
async function settings(h: CustomHarness, base: BaseInfo = ASKS) {
  hx.useBases.mockReturnValue({ [base.id]: base });
  hx.getCustom.mockResolvedValue(h);
  hx.saveCustom.mockImplementation(async (x) => x);
  await act(async () => { root.render(<SetupSettings r={rowOf(h, base.label, [], false, null, base)} onSaved={() => {}} layer="runtime" onLayer={() => {}} />); });
  await flush();
}
const sw = () => el.querySelector<HTMLButtonElement>('#setAsk');
const help = () => el.querySelector('#setAskHelp')?.textContent;
const button = (t: string) => Array.from(el.querySelectorAll('button')).find((b) => b.textContent === t) as HTMLButtonElement | undefined;

test('a harness that can ask has its own section right above Limits: its title at the same level, the switch on the title row, on by default', async () => {
  await settings(setup());
  const subs = Array.from(el.querySelectorAll('.lg-sub'));
  const titles = subs.map((s) => s.querySelector('.lg-sub-h > h3')?.textContent);
  const at = titles.indexOf('Allow asking user questions');
  expect(at).toBeGreaterThanOrEqual(0);
  expect(at).toBe(titles.indexOf('Limits') - 1);                               // a section of its own, right above Limits
  expect(subs[titles.indexOf('Limits')].querySelector('#setAsk')).toBeNull();
  const head = subs[at].querySelector('.lg-sub-h')!;                            // the title, then the switch, in one row
  expect(Array.from(head.children).map((x) => x.tagName)).toEqual(['H3', 'BUTTON']);
  expect(head.lastElementChild).toBe(sw());
  expect(head.nextElementSibling?.id).toBe('setAskHelp');                       // what it means, under the row
  expect(sw()!.getAttribute('role')).toBe('switch');
  expect(sw()!.getAttribute('aria-checked')).toBe('true');
  expect(sw()!.getAttribute('aria-labelledby')).toBe('setAskL');
  expect(el.querySelector('#setAskL')?.textContent).toBe('Allow asking user questions');
  expect(help()).toBe('The agent can stop and ask you when it needs your answer.');
});

test('turned off and saved, the harness is saved with askUser false; the layer says it is autonomous', async () => {
  await settings(setup());
  await act(async () => { sw()!.click(); });
  expect(sw()!.getAttribute('aria-checked')).toBe('false');
  expect(help()).toBe('Autonomous: the agent works on its own and never waits for your answer.');
  expect(el.querySelector('.ly-n.on small')?.textContent).toBe('Autonomous');
  await act(async () => { button('Save')!.click(); });
  await flush();
  expect(hx.saveCustom).toHaveBeenCalledTimes(1);
  expect(hx.saveCustom.mock.calls[0][0].askUser).toBe(false);
});

test('an autonomous harness reads off, and turned back on saves askUser true', async () => {
  await settings(setup({ askUser: false }));
  expect(sw()!.getAttribute('aria-checked')).toBe('false');
  await act(async () => { sw()!.click(); });
  await act(async () => { button('Save')!.click(); });
  await flush();
  expect(hx.saveCustom.mock.calls[0][0].askUser).toBe(true);
});

test('a save that did not touch the switch leaves askUser as the record has it', async () => {
  await settings(setup());
  const turns = el.querySelector<HTMLInputElement>('#setTurns')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(turns, '30');
    turns.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => { button('Save')!.click(); });
  await flush();
  expect(hx.saveCustom.mock.calls[0][0].maxStep).toBe(30);
  expect('askUser' in hx.saveCustom.mock.calls[0][0]).toBe(false);
});

test('a harness whose base cannot ask, or a catalog that does not say, has no switch', async () => {
  await settings(setup({ base: 'hermes' }), { ...ASKS, id: 'hermes', label: 'Hermes', backend: 'hermes', takesInputRequests: false } as unknown as BaseInfo);
  expect(sw()).toBeNull();
  expect(el.textContent).not.toContain('Allow asking user questions');
  act(() => root.unmount());
  root = createRoot(el);
  const { takesInputRequests: _t, ...older } = ASKS;
  await settings(setup(), older as BaseInfo);
  expect(sw()).toBeNull();
});

test('askUser absent reads as on', () => {
  expect(cfgOf(setup()).ask).toBe(true);
  expect(cfgOf(setup({ askUser: true })).ask).toBe(true);
  expect(cfgOf(setup({ askUser: false })).ask).toBe(false);
});

describe('what a save sends', () => {
  const real = jest.requireActual('@/lib/harness') as typeof harness;
  const sent = async (h: CustomHarness) => {
    const f = jest.fn(async () => ({ ok: true, status: 200, json: async () => h }));
    const was = global.fetch;
    global.fetch = f as unknown as typeof fetch;
    try { await real.saveCustom(h); } finally { global.fetch = was; }
    return JSON.parse(String((f.mock.calls[0] as unknown as [string, RequestInit])[1].body));
  };
  test('ask_user goes with the harness when it has it, either way', async () => {
    expect((await sent(setup({ askUser: false }))).ask_user).toBe(false);
    expect((await sent(setup({ askUser: true }))).ask_user).toBe(true);
  });
  test('a record without it is sent without it (absent reads as on)', async () => {
    expect('ask_user' in (await sent(setup()))).toBe(false);
  });
});
