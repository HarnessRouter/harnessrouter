/** @jest-environment jsdom */
// A level the model does not have: "Off" kept from another model, on one that always thinks, says which level its tasks get.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { BaseInfo, CustomHarness } from '@/lib/harness';

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  getCustom: jest.fn(), pluginSchemas: jest.fn(async () => []), getHarnessPlugs: jest.fn(async () => null),
  useBases: jest.fn(), useModelCatalog: jest.fn(() => null), useRuntimeDefaults: jest.fn(() => null),
  useModelCatalogRead: jest.fn(() => ({ value: null, failed: false, retry: jest.fn() })),
  oobModels: jest.fn(() => ['claude-opus-5.6', 'claude-sonnet-5.6', 'claude-opus-5.5']), oobDefaultModel: jest.fn(() => 'claude-sonnet-5.6'),
  modelAvailability: jest.fn(() => 'yes'),
}));
jest.mock('@/lib/plugs', () => ({ listPlugs: jest.fn(async () => ({ workspace: 'ws', plugs: [] })), plugAttachments: jest.fn() }));
jest.mock('@/lib/cloud-upload', () => ({ statusOne: jest.fn(async () => ({ uploaded: false })), listTargets: jest.fn(), addTarget: jest.fn(), uploadOne: jest.fn() }));
jest.mock('@/lib/environments', () => ({ listEnvironments: jest.fn(async () => []) }));
jest.mock('@/lib/providers', () => ({ providerName: jest.requireActual('@/lib/providers').providerName, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('@/lib/workspace', () => ({ ...jest.requireActual('@/lib/workspace'), useWorkspace: () => ({ current: { id: 'ws' }, defaultId: 'ws', loading: false }) }));
jest.mock('./settingsSheets', () => ({ DeleteSetupSheet: () => null, EnvPickSheet: () => null, PackageSheet: () => null, DuplicateSheet: () => null }));
jest.mock('./SkillSheet', () => ({ SkillSheet: () => null, skillDraft: jest.fn(), skillFiles: jest.fn(), skillSlug: (s: string) => s, splitSkillMd: () => null }));
jest.mock('../mcp/McpSheet', () => ({ McpSheet: () => null, authFor: jest.fn(), newMcpId: jest.fn() }));
jest.mock('../ext/AddPluginSheet', () => ({ AddPluginSheet: () => null }));

import * as harness from '@/lib/harness';
import { rowOf } from '../setups';
import { SetupSettings } from './SetupSettings';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const hx = harness as jest.Mocked<typeof harness>;
const ON = ['low', 'medium', 'high', 'xhigh'];
const BASE = { id: 'claude-code', label: 'Claude Code', backend: 'claude', status: 'ready', systemPrompt: '', defaultModel: 'claude-sonnet-5.6',
  models: [{ id: 'claude-opus-5.6', available: true, default: false, reasoning: ON }, { id: 'claude-sonnet-5.6', available: true, default: true, reasoning: ON },
    { id: 'claude-opus-5.5', available: true, default: false, reasoning: ['none', ...ON] }], tools: [], builtinSkills: [], builtinSkillsEnumerable: false } as unknown as BaseInfo;
let n = 0, root: Root, el: HTMLElement;
beforeEach(() => {
  hx.useBases.mockReturnValue({ 'claude-code': BASE });
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });
async function settings(o: Partial<CustomHarness>) {
  const h = { id: `chrn_s${++n}`, name: 'Desk', base: 'claude-code', systemPrompt: '', skills: [], plugins: [], mcpServers: [], createdAt: 1, ...o } as unknown as CustomHarness;
  hx.getCustom.mockResolvedValue(h);
  await act(async () => { root.render(<SetupSettings r={rowOf(h, 'Claude Code', [], false, null, BASE)} onSaved={() => {}} layer="harness" onLayer={() => {}} />); });
  for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); });
}
const help = (id: string) => el.querySelector(`#${id}Help`)?.textContent ?? null;

test('nothing is written under the model, whichever it is', async () => {
  await settings({ defaultModel: 'claude-opus-5.6' });
  expect(help('setModel')).toBeNull();
  await settings({});
  expect(help('setModel')).toBeNull();
});
test('thinking kept off on a model that always thinks names the level its tasks get', async () => {
  await settings({ defaultModel: 'claude-opus-5.6', reasoningEffort: 'none' });
  expect(help('setThinking')).toBe('This model always thinks; the lowest level is Low.');
  await settings({ defaultModel: 'claude-opus-5.5', reasoningEffort: 'none' });
  expect(help('setThinking')).toBeNull();
  await settings({ defaultModel: 'claude-opus-5.6', reasoningEffort: 'minimal' });
  expect(help('setThinking')).toBe('This model does not have that level. Its tasks get the nearest one it has.');
});
