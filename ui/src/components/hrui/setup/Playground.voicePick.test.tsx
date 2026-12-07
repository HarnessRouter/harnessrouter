/** @jest-environment jsdom */
// A call's voice (Richard 12-01), chosen where its model is: the text composer's own model picker at the call bar's left,
// one control, its menu the model and then the chosen model's voices, so the voice cascades from the model and the row
// stays the model picker and the call button. The pill names both. A new task starts on the setup's own voice for its
// model (the service applies it: the call names none), an open task on its last call's voice; a model chosen that does
// not have the voice puts the call back on that model's default. Nothing is offered before the catalog lists voices.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, Voice } from '@/lib/harness';

const V = (id: string, d = false): Voice => ({ id, label: id[0].toUpperCase() + id.slice(1), default: d });
const OPENAI = [V('alloy'), V('marin', true), V('cedar')];
const GEMINI = [V('Zephyr'), V('Puck', true), V('Kore')];
const mockVoices = jest.fn((_b: string, m: string): Voice[] => (m === 'gemini-3.8-live' ? GEMINI : m === 'gpt-realtime-2.1' ? OPENAI : []));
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
}));
jest.mock('@/lib/providers', () => ({ providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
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
const mockHook: { opts: HookOpts | null; phase: string } = { opts: null, phase: 'idle' };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: mockHook.phase }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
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
  mockConv.msgs = []; mockCalls.on = true; mockHook.opts = null; mockHook.phase = 'idle';
  mockTurns.mockReset(); mockTurns.mockResolvedValue({ turns: [] });
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

const picker = () => el.querySelector<HTMLButtonElement>('.pg-opts .nw-pk[aria-haspopup="listbox"]');
const pillVoice = () => picker()!.querySelector('[data-testid="pick-voice"]')?.textContent?.replace('\u00a0', ' ');
const groups = () => Array.from(document.querySelectorAll('[role="listbox"] [role="group"]'));
const optionsIn = (g: Element) => Array.from(g.querySelectorAll<HTMLButtonElement>('[role="option"]'));
const openMenu = async () => { await act(async () => { picker()!.click(); }); };

test('the one picker names the model and the voice; its menu has the model, then that model’s voices', async () => {
  await open(H());
  expect(el.querySelectorAll('.composer .nw-pk')).toHaveLength(1);              // no second dropdown in the row
  expect(picker()!.querySelector('b')!.textContent).toBe('Harness default (gpt-realtime-2.1)');
  expect(pillVoice()).toBe('· Marin');
  expect(picker()!.getAttribute('aria-label')).toBe('Model and voice for this call: Harness default (gpt-realtime-2.1), voice Marin');
  await openMenu();
  const [models, voices] = groups();
  expect(models.getAttribute('aria-label')).toBe('Model');
  expect(voices.getAttribute('aria-label')).toBe('Voice on gpt-realtime-2.1');
  expect(Array.from(document.querySelectorAll('[role="listbox"] .dd-gh')).map((h) => h.textContent)).toEqual(['Model', 'Voice']);
  expect(optionsIn(voices).map((o) => o.textContent)).toEqual(['Alloy', 'Marindefault', 'Cedar']);
  expect(optionsIn(voices).find((o) => o.getAttribute('aria-selected') === 'true')!.textContent).toBe('Marindefault');
  expect(mockHook.opts!.voice!()).toBe('');                                     // the default: the call names none
  await act(async () => { optionsIn(voices)[2].click(); });
  expect(document.querySelector('[role="listbox"]')).toBeNull();               // chosen: the menu closes
  expect(pillVoice()).toBe('· Cedar');
  expect(mockHook.opts!.voice!()).toBe('cedar');
});

test('a model chosen that has not the voice puts the call on that model’s default; one that has it keeps it', async () => {
  await open(H());
  await openMenu();
  await act(async () => { optionsIn(groups()[1])[2].click(); });                // cedar
  await openMenu();
  await act(async () => { optionsIn(groups()[0]).find((o) => o.textContent === 'gemini-3.8-live')!.click(); });
  expect(picker()!.querySelector('b')!.textContent).toBe('gemini-3.8-live');
  expect(pillVoice()).toBe('· Puck');
  expect(mockHook.opts!.model()).toBe('gemini-3.8-live');
  expect(mockHook.opts!.voice!()).toBe('');
  await openMenu();
  expect(optionsIn(groups()[1]).map((o) => o.textContent)).toEqual(['Zephyr', 'Puckdefault', 'Kore']);
  await act(async () => { optionsIn(groups()[1])[2].click(); });                // Kore
  mockVoices.mockImplementation((_b, m) => (m === 'gemini-3.8-live' ? GEMINI : [...OPENAI, V('Kore')]));
  await openMenu();
  await act(async () => { optionsIn(groups()[0]).find((o) => o.textContent === 'gpt-realtime-2.1')!.click(); });
  expect(pillVoice()).toBe('· Kore');
  expect(mockHook.opts!.voice!()).toBe('Kore');
  mockVoices.mockImplementation((_b, m) => (m === 'gemini-3.8-live' ? GEMINI : m === 'gpt-realtime-2.1' ? OPENAI : []));
});

test('a new task starts on the setup’s own voice for the model, and the call leaves it to the service', async () => {
  await open(H({ voice: 'cedar' } as Partial<CustomHarness>));
  expect(pillVoice()).toBe('· Cedar');
  expect(mockHook.opts!.voice!()).toBe('');
  // a model without it: that model's default
  await open(H({ voice: 'cedar', defaultModel: 'gemini-3.8-live' } as Partial<CustomHarness>));
  expect(pillVoice()).toBe('· Puck');
});

test('an open task’s next call starts on its last call’s voice', async () => {
  mockTurns.mockResolvedValue({ turns: [
    { id: 'resp_1', realtime: true, model: 'gemini-3.8-live', voice: 'Zephyr' },
    { id: 'resp_2', realtime: true, model: 'gemini-3.8-live', voice: 'Kore' },
  ] });
  const reply = (text: string) => ({ role: 'assistant', blocks: [{ kind: 'text', text }], files: [], status: 'done' });
  mockConv.msgs = [{ role: 'user', text: 'Hi' }, reply('Hello.'), { role: 'user', text: 'Again?' }, reply('Yes.')];
  await open(H(), { key: 'sess_1', resume: 'sess_1' });
  expect(picker()!.querySelector('b')!.textContent).toBe('gemini-3.8-live');
  expect(pillVoice()).toBe('· Kore');
  expect(mockHook.opts!.voice!()).toBe('Kore');
});

test('a call placed on the default comes back on the voice it spoke in', async () => {
  await open(H());
  await act(async () => { mockHook.opts!.onPlaced('sess_new', 'gpt-realtime-2.1', 'marin'); });
  expect(pillVoice()).toBe('· Marin');
  expect(mockHook.opts!.voice!()).toBe('marin');
});

test('search finds a voice as it finds a model', async () => {
  await open(H());
  await openMenu();
  const q = document.querySelector<HTMLInputElement>('[role="listbox"] .dd-q')!;
  expect(q.placeholder).toBe('Search models and voices');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(q, 'ced');
    q.dispatchEvent(new Event('input', { bubbles: true }));
  });
  expect(optionsIn(groups()[0])).toHaveLength(0);
  expect(optionsIn(groups()[1]).map((o) => o.textContent)).toEqual(['Cedar']);
  await act(async () => { q.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
  expect(mockHook.opts!.voice!()).toBe('cedar');
});

test('nothing is offered before the catalog lists the model’s voices, and a text setup has none', async () => {
  mockVoices.mockReturnValue([]);
  await open(H());
  expect(picker()!.querySelector('[data-testid="pick-voice"]')).toBeNull();
  await openMenu();
  expect(document.querySelector('[role="listbox"] .dd-gh')).toBeNull();
  mockVoices.mockImplementation((_b, m) => (m === 'gemini-3.8-live' ? GEMINI : m === 'gpt-realtime-2.1' ? OPENAI : []));
  await open(H({ base: 'hermes', defaultModel: 'gpt-5.4' }));
  expect(el.querySelector('[data-testid="pick-voice"]')).toBeNull();
});
