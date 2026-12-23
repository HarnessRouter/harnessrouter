/** @jest-environment jsdom */
// A GPT-Live voice model's brain model: chosen in the call bar's one menu, between the model and
// its voice, and saved on the setup (a call never names one). A setup with none is given the one shown when its call is
// placed. A model that thinks for itself has none.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, Voice } from '@/lib/harness';

const V = (id: string, d = false): Voice => ({ id, label: id[0].toUpperCase() + id.slice(1), default: d });
const OPENAI = [V('alloy'), V('marin', true), V('cedar')];
const GEMINI = [V('Zephyr'), V('Puck', true), V('Kore')];
const mockVoices = jest.fn((_b: string, m: string): Voice[] => (m === 'gemini-3.8-live' ? GEMINI : m === 'gpt-realtime-2.1' || m.startsWith('gpt-live') ? OPENAI : []));
// the catalog's brains (mocked): two GPT-Live models with brains, one with none set up here
const mockBrains: Record<string, { id: string; label: string; provider?: string }[]> = {
  // the second says which connection it runs on; the first, from a service before it did, does not
  'gpt-live-1.2': [{ id: 'gpt-6.1-sol', label: 'gpt-6.1-sol' }, { id: 'claude-sonnet-5.5', label: 'Claude Sonnet 5.5', provider: 'vercel' }],
  'gpt-live-1.1': [],
};
const mockGet = jest.fn(async (_id: string): Promise<CustomHarness | null> => null);
const mockSave = jest.fn(async (h: CustomHarness) => h);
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
  getCustom: (id: string) => mockGet(id), saveCustom: (h: CustomHarness) => mockSave(h),
}));
jest.mock('@/lib/providers', () => ({ providerName: jest.requireActual('@/lib/providers').providerName, providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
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
type HookOpts = { sid: () => string | null; model: () => string; voice?: () => string; ready?: () => Promise<void>; onPlaced: (s: string, m: string, v?: string) => void; onTurn: (e: unknown) => void; onOver: (s: string | null) => void };
const mockHook: { opts: HookOpts | null; phase: string; more: Record<string, unknown> } = { opts: null, phase: 'idle', more: {} };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: mockHook.phase, ...mockHook.more }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
});

import { toast } from '../toast';
import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;
let root: Root; let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 6; i++) await act(async () => { await Promise.resolve(); }); };
async function open(h: CustomHarness, slot: Partial<Slot> = {}) {
  mockGet.mockResolvedValue(h);
  await act(async () => {
    root.render(<Playground r={rowOf(h, h.base === 'realtime' ? 'Realtime Harness' : 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
beforeEach(() => {
  mockConv.msgs = []; mockCalls.on = true; mockHook.opts = null; mockHook.phase = 'idle'; mockHook.more = {};
  mockSave.mockReset().mockImplementation(async (h) => h);
  mockTurns.mockReset(); mockTurns.mockResolvedValue({ turns: [] });
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

const picker = () => el.querySelector<HTMLButtonElement>('.pg-opts .nw-pk[aria-haspopup="listbox"]');
const pillVoice = () => picker()!.querySelector('[data-testid="pick-voice"]')?.textContent?.replace('\u00a0', ' ');
const groups = () => Array.from(document.querySelectorAll('[role="listbox"] [role="group"]'));
const optionsIn = (g: Element) => Array.from(g.querySelectorAll<HTMLButtonElement>('[role="option"]'));
const openMenu = async () => { await act(async () => { picker()!.click(); }); };

const pillBrain = () => picker()!.querySelector('[data-testid="pick-brain"]')?.textContent?.replace('\u00a0', ' ');
const brainGroup = () => document.querySelector('[role="listbox"] [data-testid="brain-group"]');
const LIVE = 'gpt-live-1.2';

test('a GPT-Live call’s menu is the model, its brain model, then its voice, and the pill names all three', async () => {
  await open(H({ defaultModel: LIVE, brainModel: 'claude-sonnet-5.5' }));
  expect(el.querySelectorAll('.composer .nw-pk')).toHaveLength(1);              // no second control in the row
  expect(pillBrain()).toBe('· Claude Sonnet 5.5');
  expect(pillVoice()).toBe('· Marin');
  await openMenu();
  expect(Array.from(document.querySelectorAll('[role="listbox"] .dd-gh')).map((h) => h.textContent)).toEqual(['Model', 'Brain model', 'Voice']);
  const [models, brains] = groups();
  expect(optionsIn(brains).map((o) => [o.textContent, o.getAttribute('aria-selected')])).toEqual([['gpt-6.1-sol', 'false'], ['Claude Sonnet 5.5your Vercel AI Gateway key', 'true']]);
  // a model that thinks for itself has none
  await act(async () => { optionsIn(models).find((o) => o.textContent === 'gpt-realtime-2.1')!.click(); });
  expect(pillBrain()).toBeUndefined();
  await openMenu();
  expect(brainGroup()).toBeNull();
});

test('a brain model chosen in the call bar is saved on the setup, once; the call itself names none', async () => {
  await open(H({ defaultModel: LIVE, brainModel: 'gpt-6.1-sol' }));
  await openMenu();
  await act(async () => { optionsIn(brainGroup()!)[1].click(); });
  await flush();
  expect(pillBrain()).toBe('· Claude Sonnet 5.5');
  expect(mockSave.mock.calls.map((c) => c[0].brainModel)).toEqual(['claude-sonnet-5.5']);
  await act(async () => { await mockHook.opts!.ready!(); });
  expect(mockSave).toHaveBeenCalledTimes(1);
  expect(Object.keys(mockHook.opts!)).not.toContain('brain');
});

test('a setup with no brain model is given the one shown before its call is placed, and nothing is saved until then', async () => {
  await open(H({ defaultModel: LIVE, brainModel: null }));
  expect(pillBrain()).toBe('· gpt-6.1-sol');
  expect(mockSave).not.toHaveBeenCalled();
  await act(async () => { await mockHook.opts!.ready!(); });
  expect(mockSave.mock.calls.map((c) => c[0].brainModel)).toEqual(['gpt-6.1-sol']);
});

test('a brain model that is not offered any more is replaced before the call, and said', async () => {
  await open(H({ defaultModel: LIVE, brainModel: 'gone' }));
  await act(async () => { await mockHook.opts!.ready!(); });
  expect(mockSave).toHaveBeenCalledTimes(1);
  expect(mockSave.mock.calls[0][0].brainModel).not.toBe('gone');
  expect(toast).toHaveBeenCalledWith(expect.stringMatching(/^gone isn’t offered any more\. This call uses /));
});

test('a save that hangs holds a call for five seconds at most', async () => {
  await open(H({ defaultModel: LIVE }));
  jest.useFakeTimers();
  try {
    mockSave.mockImplementation(() => new Promise(() => {}));
    let over = false;
    void mockHook.opts!.ready!().then(() => { over = true; });
    await act(async () => { await jest.advanceTimersByTimeAsync(4900); });
    expect(over).toBe(false);
    await act(async () => { await jest.advanceTimersByTimeAsync(200); });
    expect(over).toBe(true);
  } finally { jest.useRealTimers(); }
});

test('a brain model that could not be saved goes back to the setup’s own, and says so', async () => {
  await open(H({ defaultModel: LIVE, brainModel: 'gpt-6.1-sol' }));
  mockSave.mockRejectedValueOnce(new Error('503'));
  await openMenu();
  await act(async () => { optionsIn(brainGroup()!)[1].click(); });
  await flush();
  expect(pillBrain()).toBe('· gpt-6.1-sol');
  expect(toast).toHaveBeenCalledWith('The brain model wasn’t saved. Try again.');
});

test('a GPT-Live model with no brain model set up on this instance says so', async () => {
  await open(H({ defaultModel: 'gpt-live-1.1' }));
  expect(pillBrain()).toBeUndefined();
  await openMenu();
  expect(brainGroup()!.textContent).toBe('Brain modelNo brain model is set up on this instance.');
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

test('a text setup’s menu has no brain model', async () => {
  await open(H({ base: 'hermes', defaultModel: 'gpt-5.4' }));
  await openMenu();
  expect(brainGroup()).toBeNull();
});
