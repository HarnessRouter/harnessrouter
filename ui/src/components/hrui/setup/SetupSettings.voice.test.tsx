/** @jest-environment jsdom */
// A Realtime setup's own voice (Richard 12-01): in Settings › Agent harness, under its default model, one field per row,
// its label above it. The voices are the chosen model's own, as the server's catalog lists them, so the field follows
// the model: a model chosen that does not have the voice set puts the setup back on that model's default. A setup on a
// base that does not speak has no Voice field.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { BaseInfo, CustomHarness, Voice } from '@/lib/harness';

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
const mockSheet = jest.fn();
jest.mock('../ext/AddPluginSheet', () => ({ AddPluginSheet: (p: unknown) => { mockSheet(p); return null; } }));
jest.mock('../ext/pluginParts', () => ({
  ...jest.requireActual('../ext/pluginParts'),
  Logo: ({ mark }: { mark?: { src: string } }) => (mark ? <img className="mark" src={mark.src} alt="" /> : null),
}));
jest.mock('./SkillSheet', () => ({ SkillSheet: () => null, skillDraft: jest.fn(), skillFiles: jest.fn(), skillSlug: (s: string) => s, splitSkillMd: () => null }));
jest.mock('./settingsSheets', () => ({ DeleteSetupSheet: () => null, EnvPickSheet: () => null, PackageSheet: () => null, DuplicateSheet: () => null }));

import * as harness from '@/lib/harness';
import { rowOf } from '../setups';
import { SetupSettings } from './SetupSettings';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const hx = harness as jest.Mocked<typeof harness>;

const RT = 'gpt-realtime-2.1', GEM = 'gemini-3.8-live';
const V = (id: string, d = false): Voice => ({ id, label: id[0].toUpperCase() + id.slice(1), default: d });
const OPENAI = [V('alloy'), V('ash'), V('marin', true), V('cedar')];
const GEMINI = [V('Zephyr'), V('Puck', true), V('Kore')];
const BASE = { id: 'realtime', label: 'Realtime Harness', backend: 'realtime', status: 'ready', systemPrompt: '', defaultModel: RT,
  models: [], tools: [], builtinSkills: [], builtinSkillsEnumerable: false } as unknown as BaseInfo;
const setup = (o: Partial<CustomHarness> = {}) => ({
  id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: 'Take bookings.', skills: [], plugins: [],
  mcpServers: [], createdAt: 1, ...o,
}) as unknown as CustomHarness;

let root: Root;
let el: HTMLElement;
beforeEach(() => {
  hx.useBases.mockReturnValue({ realtime: BASE });
  hx.oobModels.mockReturnValue([RT, GEM]);
  (hx.oobDefaultModel as jest.Mock).mockReturnValue(RT);
  hx.modelVoices.mockImplementation((_b, m) => (m === GEM ? GEMINI : m === RT ? OPENAI : []));
  el = document.createElement('div');
  el.id = 'hrui';
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); jest.clearAllMocks(); });

const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); }); };
async function settings(h: CustomHarness, label = 'Realtime Harness', base = BASE) {
  hx.getCustom.mockResolvedValue(h);
  await act(async () => { root.render(<SetupSettings r={rowOf(h, label, [], false, null, base)} onSaved={() => {}} layer="harness" onLayer={() => {}} />); });
  await flush();
}
const voiceSel = () => el.querySelector<HTMLSelectElement>('#setVoice');
const optionsOf = (s: HTMLSelectElement | null) => Array.from(s?.options || []).map((o) => [o.value, o.textContent]);
const choose = async (s: HTMLSelectElement, v: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(s, v);
    s.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await flush();
};
const button = (t: string) => Array.from(el.querySelectorAll('button')).find((b) => b.textContent === t) as HTMLButtonElement | undefined;

test('a Realtime setup has a Voice field under its default model: a label above a full-width list of the model’s voices', async () => {
  await settings(setup());
  const fields = Array.from(el.querySelectorAll('.lg-sub .set-f'));
  expect(fields.map((f) => f.querySelector('label')?.textContent)).toEqual(['Default model', 'Voice']);
  const f = fields[1];
  expect(f.firstElementChild?.tagName).toBe('LABEL');
  expect(f.querySelector('label')?.getAttribute('for')).toBe('setVoice');
  expect(voiceSel()!.className).toBe('set-in');
  // no voice of its own: the model's default is its choice, named
  expect(voiceSel()!.value).toBe('');
  expect(optionsOf(voiceSel())).toEqual([['', 'Model default (Marin)'], ['alloy', 'Alloy'], ['ash', 'Ash'], ['marin', 'Marin · default'], ['cedar', 'Cedar']]);
});

test('a setup with a voice of its own shows it, and saves the one chosen', async () => {
  hx.saveCustom.mockImplementation(async (h) => h);
  await settings(setup({ voice: 'cedar' }));
  expect(voiceSel()!.value).toBe('cedar');
  expect(optionsOf(voiceSel()).map(([v]) => v)).toEqual(['alloy', 'ash', 'marin', 'cedar']);
  await choose(voiceSel()!, 'ash');
  await act(async () => { button('Save')!.click(); });
  await flush();
  expect(hx.saveCustom).toHaveBeenCalledWith(expect.objectContaining({ voice: 'ash' }));
});

test('a model chosen that has the voice keeps it, and one that does not puts the setup on its own default', async () => {
  await settings(setup({ voice: 'cedar' }));
  const model = el.querySelector<HTMLSelectElement>('#setModel')!;
  await choose(model, GEM);
  expect(voiceSel()!.value).toBe('');
  expect(optionsOf(voiceSel())).toEqual([['', 'Model default (Puck)'], ['Zephyr', 'Zephyr'], ['Puck', 'Puck · default'], ['Kore', 'Kore']]);
  await choose(voiceSel()!, 'Kore');
  hx.modelVoices.mockImplementation((_b, m) => (m === GEM ? GEMINI : m === RT ? [...OPENAI, V('Kore')] : []));
  await choose(model, RT);
  expect(voiceSel()!.value).toBe('Kore');                         // the new model has it too: kept
});

test('a setup on a base that does not speak has no Voice field', async () => {
  hx.modelVoices.mockReturnValue([]);
  const hermes = { ...BASE, id: 'hermes', label: 'Hermes', backend: 'hermes' } as unknown as BaseInfo;
  hx.useBases.mockReturnValue({ hermes });
  await settings(setup({ base: 'hermes', defaultModel: 'gpt-5.4' }), 'Hermes', hermes);
  expect(voiceSel()).toBeNull();
  expect(el.textContent).not.toContain('Voice');
});
