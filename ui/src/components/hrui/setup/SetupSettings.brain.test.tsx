/** @jest-environment jsdom */
// A GPT-Live setup's brain model (Richard 12-18: pick the voice model, then its brain model). A voice model that only
// speaks and listens thinks and runs its tools with a brain model: in Settings › Agent harness, under the model and its
// voice, one field per row, its label above a full-width list of the brains the server offers for that model. The field
// follows the model: another GPT-Live model keeps the brain where it offers it, else starts on its first; a model that
// thinks for itself has no field, and Save clears it. With none set up on this instance the field says so, with no
// options made up. A brain the server refuses is said on the field.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { BaseInfo, Brain, CustomHarness, Voice } from '@/lib/harness';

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
  modelVoices: jest.fn(() => []), modelBrains: jest.fn(() => []), modelTakesBrain: jest.fn(() => false),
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
jest.mock('../ext/pluginParts', () => ({
  ...jest.requireActual('../ext/pluginParts'),
  Logo: ({ mark }: { mark?: { src: string } }) => (mark ? <img className="mark" src={mark.src} alt="" /> : null),
}));
jest.mock('./SkillSheet', () => ({ SkillSheet: () => null, skillDraft: jest.fn(), skillFiles: jest.fn(), skillSlug: (s: string) => s, splitSkillMd: () => null }));
jest.mock('./settingsSheets', () => ({ DeleteSetupSheet: () => null, EnvPickSheet: () => null, PackageSheet: () => null, DuplicateSheet: () => null }));

import * as harness from '@/lib/harness';
import { toast } from '../toast';
import { rowOf } from '../setups';
import { SetupSettings } from './SetupSettings';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const hx = harness as jest.Mocked<typeof harness>;

// the catalog as the server lists it (mocked): two GPT-Live models with brains of their own, one with none set up here,
// and a voice model that thinks for itself
const RT = 'gpt-realtime-2.1', LIVE = 'gpt-live-1.2', LIVE_OLD = 'gpt-live-1.1', LIVE_BARE = 'gpt-live-1.0';
const B = (id: string, label = id): Brain => ({ id, label });
const BRAINS: Record<string, Brain[]> = {
  [LIVE]: [B('gpt-6.1-sol'), B('claude-sonnet-5.5', 'Claude Sonnet 5.5')],
  [LIVE_OLD]: [B('claude-sonnet-5.5', 'Claude Sonnet 5.5'), B('gpt-6-luna')],
  [LIVE_BARE]: [],
};
const VOICES: Voice[] = [{ id: 'marin', label: 'Marin', default: true }, { id: 'cedar', label: 'Cedar', default: false }];
const BASE = { id: 'realtime', label: 'Realtime Harness', backend: 'realtime', status: 'ready', systemPrompt: '', defaultModel: RT,
  models: [], tools: [], builtinSkills: [], builtinSkillsEnumerable: false } as unknown as BaseInfo;
// each its own id: a draft is kept per setup for the life of the tab (settingsModel keepDraft)
let n = 0;
const setup = (o: Partial<CustomHarness> = {}) => ({
  id: `chrn_b${++n}`, name: 'Front desk', base: 'realtime', defaultModel: LIVE, brainModel: 'gpt-6.1-sol', systemPrompt: 'Take bookings.',
  skills: [], plugins: [], mcpServers: [], createdAt: 1, ...o,
}) as unknown as CustomHarness;

let root: Root;
let el: HTMLElement;
beforeEach(() => {
  hx.useBases.mockReturnValue({ realtime: BASE });
  hx.oobModels.mockReturnValue([RT, LIVE, LIVE_OLD, LIVE_BARE]);
  (hx.oobDefaultModel as jest.Mock).mockReturnValue(RT);
  hx.modelVoices.mockImplementation(() => VOICES);
  hx.modelTakesBrain.mockImplementation((_b, m) => m in BRAINS);
  hx.modelBrains.mockImplementation((_b, m) => BRAINS[m] || []);
  hx.saveCustom.mockImplementation(async (h) => h);
  el = document.createElement('div');
  el.id = 'hrui';
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); jest.clearAllMocks(); });

const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); }); };
async function settings(h: CustomHarness) {
  hx.getCustom.mockResolvedValue(h);
  await act(async () => { root.render(<SetupSettings r={rowOf(h, 'Realtime Harness', [], false, null, BASE)} onSaved={() => {}} layer="harness" onLayer={() => {}} />); });
  await flush();
}
const sel = (id: string) => el.querySelector<HTMLSelectElement>(`#${id}`);
const brainSel = () => sel('setBrain');
const optionsOf = (s: HTMLSelectElement | null) => Array.from(s?.options || []).map((o) => [o.value, o.textContent]);
const choose = async (s: HTMLSelectElement, v: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(s, v);
    s.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await flush();
};
const button = (t: string) => Array.from(el.querySelectorAll('button')).find((b) => b.textContent === t) as HTMLButtonElement | undefined;
const save = async () => { await act(async () => { button('Save')!.click(); }); await flush(); };
const help = () => el.querySelector('#setBrainHelp');

test('a GPT-Live setup has a Brain model field under its model and voice: a label above a full-width list of the model’s brains', async () => {
  await settings(setup());
  const fields = Array.from(el.querySelectorAll('.lg-sub .set-f'));
  expect(fields.map((f) => f.querySelector('label')?.textContent)).toEqual(['Default model', 'Voice', 'Brain model']);
  const f = fields[2];
  expect(f.firstElementChild?.tagName).toBe('LABEL');
  expect(f.querySelector('label')?.getAttribute('for')).toBe('setBrain');
  // the same markup and class as the model field above it
  expect(brainSel()!.className).toBe(sel('setModel')!.className);
  expect(brainSel()!.value).toBe('gpt-6.1-sol');
  expect(optionsOf(brainSel())).toEqual([['gpt-6.1-sol', 'gpt-6.1-sol'], ['claude-sonnet-5.5', 'Claude Sonnet 5.5']]);
  expect(help()!.textContent).toBe('Thinks and runs tools while the voice model talks.');
  expect(brainSel()!.getAttribute('aria-describedby')).toBe('setBrainHelp');
});

test('the brain chosen is saved with the rest', async () => {
  await settings(setup());
  await choose(brainSel()!, 'claude-sonnet-5.5');
  await save();
  expect(hx.saveCustom).toHaveBeenCalledWith(expect.objectContaining({ defaultModel: LIVE, brainModel: 'claude-sonnet-5.5' }));
});

test('another GPT-Live model keeps the brain where it offers it, else starts on its first', async () => {
  await settings(setup({ brainModel: 'claude-sonnet-5.5' }));
  const model = sel('setModel')!;
  await choose(model, LIVE_OLD);
  expect(brainSel()!.value).toBe('claude-sonnet-5.5');                 // offered there too: kept
  expect(optionsOf(brainSel()).map(([v]) => v)).toEqual(['claude-sonnet-5.5', 'gpt-6-luna']);
  await choose(brainSel()!, 'gpt-6-luna');
  await choose(model, LIVE);
  expect(brainSel()!.value).toBe('claude-sonnet-5.5');                 // not offered: the saved one, which this model offers
  await settings(setup({ brainModel: 'gpt-6.1-sol' }));
  await choose(sel('setModel')!, LIVE_OLD);
  expect(brainSel()!.value).toBe('claude-sonnet-5.5');                 // neither offered: its first
  await save();
  expect(hx.saveCustom).toHaveBeenLastCalledWith(expect.objectContaining({ defaultModel: LIVE_OLD, brainModel: 'claude-sonnet-5.5' }));
});

test('a model that thinks for itself has no Brain model field, and Save clears the brain', async () => {
  await settings(setup());
  await choose(sel('setModel')!, RT);
  expect(brainSel()).toBeNull();
  expect(el.textContent).not.toContain('Brain model');
  await save();
  expect(hx.saveCustom).toHaveBeenCalledWith(expect.objectContaining({ defaultModel: RT, brainModel: null }));
  // and back on a GPT-Live model before Save: its first brain again
  await settings(setup({ defaultModel: RT, brainModel: null }));
  expect(brainSel()).toBeNull();
  await choose(sel('setModel')!, LIVE);
  expect(brainSel()!.value).toBe('gpt-6.1-sol');
});

test('a setup that has none yet asks for one, and opening it changes nothing', async () => {
  await settings(setup({ brainModel: null }));
  expect(brainSel()!.value).toBe('');
  expect(optionsOf(brainSel())[0]).toEqual(['', 'Choose a brain model']);
  expect(help()!.textContent).toBe(`Calls on ${LIVE} need one. It thinks and runs tools while the voice model talks.`);
  // nothing changed: nothing to save
  expect(button('Save')).toBeUndefined();
});

test('with none set up on this instance the field says so, with no options made up', async () => {
  await settings(setup({ defaultModel: LIVE_BARE, brainModel: null }));
  const f = Array.from(el.querySelectorAll('.lg-sub .set-f')).find((x) => x.querySelector('label')?.textContent === 'Brain model')!;
  expect(f.querySelector('select')).toBeNull();
  expect(f.querySelector('.set-ro')!.textContent).toBe('No brain model is set up on this instance.');
  expect(help()!.textContent).toBe(`Calls on ${LIVE_BARE} can’t start without one.`);
});

test('a brain the server refuses is said on the field, in its words, until the field changes', async () => {
  const said = 'That brain model is not offered on this instance.';
  hx.saveCustom.mockRejectedValueOnce(Object.assign(new Error(said),
    { status: 422, code: 'model_unavailable', param: 'brain_model' }));
  await settings(setup());
  await choose(brainSel()!, 'claude-sonnet-5.5');
  await save();
  expect(help()!.textContent).toBe(said);
  expect(help()!.className).toBe('set-help say-bad');
  expect(brainSel()!.getAttribute('aria-invalid')).toBe('true');
  expect(toast).toHaveBeenLastCalledWith(said);
  // still unsaved: the change stays, and the next choice puts the refusal away
  expect(button('Save')).toBeDefined();
  await choose(brainSel()!, 'gpt-6.1-sol');
  expect(help()!.className).toBe('set-help');
  expect(brainSel()!.getAttribute('aria-invalid')).toBeNull();
});

test('a refusal that names another field is not said on the brain’s', async () => {
  hx.saveCustom.mockRejectedValueOnce(Object.assign(new Error('The name is taken.'), { status: 422, code: 'invalid_input', param: 'name' }));
  await settings(setup());
  await choose(brainSel()!, 'claude-sonnet-5.5');
  await save();
  expect(help()!.textContent).toBe('Thinks and runs tools while the voice model talks.');
  expect(toast).toHaveBeenLastCalledWith('The name is taken.');
});
