/** @jest-environment jsdom */
// A GPT-Live voice model's brain model (Richard 12-18), as the call bar's model picker says it: the setup's own, chosen
// in Settings, never per call, so the picker gains no control. Under each GPT-Live model in its menu, a quiet line says
// which brain it thinks with; with none chosen the line says so and leads to Settings; with none set up on this
// instance it says that. A model that thinks for itself has no line, and a call never names a brain.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, Voice } from '@/lib/harness';

const V = (id: string, d = false): Voice => ({ id, label: id[0].toUpperCase() + id.slice(1), default: d });
const OPENAI = [V('alloy'), V('marin', true), V('cedar')];
const GEMINI = [V('Zephyr'), V('Puck', true), V('Kore')];
const mockVoices = jest.fn((_b: string, m: string): Voice[] => (m === 'gemini-3.8-live' ? GEMINI : m === 'gpt-realtime-2.1' || m.startsWith('gpt-live') ? OPENAI : []));
// the catalog's brains (mocked): two GPT-Live models with brains, one with none set up here
const mockBrains: Record<string, { id: string; label: string }[]> = {
  'gpt-live-1.2': [{ id: 'gpt-6.1-sol', label: 'gpt-6.1-sol' }, { id: 'claude-sonnet-5.5', label: 'Claude Sonnet 5.5' }],
  'gpt-live-1.1': [],
};
const mockConv = { send: jest.fn(async () => true), adopt: jest.fn(), msgs: [] as unknown[] };
const mockFeed = { made: [] as string[], folded: [] as unknown[], ended: 0 };
const mockRecord = jest.fn(async () => [{ id: 'resp_1' }]);
jest.mock('@/lib/conversation', () => ({
  isInternalOutput: () => false,
  useHarnessBus: () => {},
  useConversationTurn: () => ({
    msgs: mockConv.msgs, busy: false, stopping: false, liveSessionId: '', loadFailed: false, reload: jest.fn(),
    send: mockConv.send, stop: () => {}, setMsgs: () => {}, adopt: mockConv.adopt,
  }),
  callFeed: (sid: string) => { mockFeed.made.push(sid); return { fold: (e: unknown) => mockFeed.folded.push(e), end: () => { mockFeed.ended += 1; } }; },
  readCallRecord: (...a: unknown[]) => mockRecord(...(a as [])),
}));
const mockTurns = jest.fn(async (): Promise<{ turns: unknown[] }> => ({ turns: [] }));
jest.mock('@/lib/chat', () => ({ loadSessionTurns: () => mockTurns() }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } }, failed: false, retry: jest.fn() }),
  modelAvailability: () => 'yes',
  modelVoices: (b: string, m: string) => mockVoices(b, m),
  oobModels: () => ['gpt-realtime-2.1', 'gpt-live-1.2', 'gpt-live-1.1'],
  modelTakesBrain: (_b: string, m: string) => m in mockBrains,
  modelBrains: (_b: string, m: string) => mockBrains[m] || [],
}));
jest.mock('@/lib/providers', () => ({ providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('next/link', () => ({ __esModule: true, default: ({ href, children, ...p }: { href: string; children: React.ReactNode }) => <a href={href} {...p}>{children}</a> }));
jest.mock('../Skel', () => ({ Skel: () => null, SkLine: () => null, SkThread: () => null }));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
// each reply's line (the Playground's own `actions`), drawn under its turn
jest.mock('./AgentTurns', () => ({
  AgentTurns: ({ msgs, actions }: { msgs: { role: string }[]; actions?: (t: number, m: unknown) => React.ReactNode }) => (
    <div>{msgs.filter((m) => m.role === 'assistant').map((m, t) => <div key={t} data-testid="reply-line">{actions?.(t, m)}</div>)}</div>),
  harnessMark: () => ({ mark: null, motion: null }),
}));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div>{children}{composer}</div>,
  AgentComposer: ({ left, right }: { left?: React.ReactNode; right?: React.ReactNode }) => (
    <div className="composer"><textarea aria-label="message" />{left}{right}</div>),
}), { virtual: true });
const mockCalls = { on: true as boolean | null };
jest.mock('../call/voiceCall', () => ({ ...jest.requireActual('../call/voiceCall'), useVoiceCalls: () => mockCalls.on }));
type HookOpts = { sid: () => string | null; model: () => string; voice?: () => string; onPlaced: (s: string, m: string, v?: string) => void; onTurn: (e: unknown) => void; onOver: (s: string | null) => void };
const mockHook: { opts: HookOpts | null; phase: string; more: Record<string, unknown> } = { opts: null, phase: 'idle', more: {} };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: mockHook.phase, ...mockHook.more }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
});

import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;
let root: Root; let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 6; i++) await act(async () => { await Promise.resolve(); }); };
async function open(h: CustomHarness, slot: Partial<Slot> = {}) {
  await act(async () => {
    root.render(<Playground r={rowOf(h, h.base === 'realtime' ? 'Realtime Harness' : 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
beforeEach(() => {
  mockConv.msgs = []; mockCalls.on = true; mockHook.opts = null; mockHook.phase = 'idle'; mockHook.more = {};
  mockTurns.mockReset(); mockTurns.mockResolvedValue({ turns: [] });
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

const picker = () => el.querySelector<HTMLButtonElement>('.pg-opts .nw-pk[aria-haspopup="listbox"]');
const pillVoice = () => picker()!.querySelector('[data-testid="pick-voice"]')?.textContent?.replace('\u00a0', ' ');
const groups = () => Array.from(document.querySelectorAll('[role="listbox"] [role="group"]'));
const optionsIn = (g: Element) => Array.from(g.querySelectorAll<HTMLButtonElement>('[role="option"]'));
const openMenu = async () => { await act(async () => { picker()!.click(); }); };

const brainLines = () => Array.from(document.querySelectorAll<HTMLElement>('[role="listbox"] [data-testid="pick-brain"]'));
const rowOfModel = (name: string) => optionsIn(groups()[0]).find((o) => o.querySelector('b')!.textContent === name)!;
const lineOf = (row: HTMLElement) => document.getElementById(row.getAttribute('aria-describedby') || '');
/** the page drawn afresh (a menu left open stays open across a new draw of the same page) */
const anew = () => { act(() => root.unmount()); root = createRoot(el); };

test('under each GPT-Live model the menu says, in a quiet line, which brain the setup thinks with; the pill and row stay as they were', async () => {
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: 'claude-sonnet-5.5' }));
  expect(el.querySelectorAll('.composer .nw-pk')).toHaveLength(1);              // no new control in the row
  expect(picker()!.querySelector('b')!.textContent).toBe('gpt-live-1.2');
  await openMenu();
  // the setup's own model, then the base's: a line under each GPT-Live model, none under the one that thinks for itself
  const live = rowOfModel('gpt-live-1.2');
  expect(lineOf(live)!.textContent).toBe('Thinks with Claude Sonnet 5.5');
  expect(live.contains(lineOf(live))).toBe(true);                               // part of the option: a quiet second line
  expect(live.querySelector('.grow small')!.className).toBe('');
  expect(rowOfModel('gpt-realtime-2.1').getAttribute('aria-describedby')).toBeNull();
  // a GPT-Live model with none set up here says so, and Settings cannot help there
  const bare = rowOfModel('gpt-live-1.1');
  expect(lineOf(bare)!.textContent).toBe('No brain model is set up on this instance.');
  expect(lineOf(bare)!.className).toBe('warn');
  expect(document.querySelector('[role="listbox"] a')).toBeNull();
  // a brain this model does not offer: said, with the way to Settings
  mockBrains['gpt-live-1.0'] = [{ id: 'gpt-6-luna', label: 'gpt-6-luna' }];
  anew();
  await open(H({ defaultModel: 'gpt-live-1.0', brainModel: 'claude-sonnet-5.5' }));
  await openMenu();
  expect(lineOf(rowOfModel('gpt-live-1.0'))!.textContent).toBe('Its brain model isn’t offered with this model. Open Settings');
  delete mockBrains['gpt-live-1.0'];
  // the brain named by its id is set as a model name is
  anew();
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: 'gpt-6.1-sol' }));
  await openMenu();
  expect(lineOf(rowOfModel('gpt-live-1.2'))!.querySelector('.mono')!.textContent).toBe('gpt-6.1-sol');
});

test('a setup with no brain model: the GPT-Live row says so and leads to Settings, on its Agent harness layer', async () => {
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: null }));
  await openMenu();
  const live = rowOfModel('gpt-live-1.2');
  const line = lineOf(live)!;
  expect(line.textContent).toBe('No brain model chosen. Open Settings');
  expect(line.className).toBe('pg-brain warn');
  // beside the option, never inside it (an option cannot hold a link)
  expect(live.contains(line)).toBe(false);
  expect(live.querySelector('a')).toBeNull();
  const a = line.querySelector('a')!;
  expect(a.getAttribute('href')).toBe('/studio/chrn_v?tab=settings&layer=harness');
  expect(a.className).toBe('link-q inl');
  // following it closes the menu (the page's own navigation is not this test's)
  a.addEventListener('click', (e) => e.preventDefault());
  await act(async () => { a.click(); });
  expect(document.querySelector('[role="listbox"]')).toBeNull();
});

test('a call is never placed with a brain: the model chosen is all it names', async () => {
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: 'gpt-6.1-sol' }));
  await openMenu();
  await act(async () => { rowOfModel('gpt-live-1.1').click(); });
  expect(mockHook.opts!.model()).toBe('gpt-live-1.1');
  expect(Object.keys(mockHook.opts!)).not.toContain('brain');
});

test('a call refused for want of a brain model says the service’s words in the bar’s error place, with the way to Settings', async () => {
  const said = 'Choose a brain model in this agent’s settings before calling on gpt-live-1.2.';
  mockHook.phase = 'failed';
  mockHook.more = { error: said, retry: true, fix: 'brain' };
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: null }));
  const err = el.querySelector('[data-testid="call-error"]')!;
  expect(err.textContent).toBe(`${said} Open Settings`);
  const a = err.querySelector('a')!;
  expect(a.getAttribute('href')).toBe('/studio/chrn_v?tab=settings&layer=harness');
  // any other failure has no such way
  mockHook.more = { error: 'The call could not be placed.', retry: true };
  await open(H({ defaultModel: 'gpt-live-1.2', brainModel: null }), { key: 'k2' });
  expect(el.querySelector('[data-testid="call-error"] a')).toBeNull();
});

test('a text setup’s menu has no brain lines', async () => {
  await open(H({ base: 'hermes', defaultModel: 'gpt-5.4' }));
  await openMenu();
  expect(brainLines()).toHaveLength(0);
});
