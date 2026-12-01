/** @jest-environment jsdom */
// A Realtime setup is talked to by voice (Richard 11-30): its task has Start call in the composer's place and no
// message box, nothing is ever sent for it as text, and a call placed on a new task makes the task (this conversation
// becomes it, the page lists it), with its live turns folded into this conversation and its record read once over.
// A text setup keeps its composer.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness } from '@/lib/harness';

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
jest.mock('@/lib/chat', () => ({ loadSessionTurns: jest.fn(async () => ({ turns: [] })) }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } }, failed: false, retry: jest.fn() }),
  modelAvailability: () => 'yes',
}));
jest.mock('@/lib/providers', () => ({ providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Skel', () => ({ Skel: () => null, SkLine: () => null, SkThread: () => null }));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
jest.mock('./AgentTurns', () => ({ AgentTurns: () => null, harnessMark: () => ({ mark: null, motion: null }) }));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div>{children}{composer}</div>,
  AgentComposer: () => <div className="composer"><textarea aria-label="message" /></div>,
}), { virtual: true });
const mockCalls = { on: true as boolean | null };
jest.mock('../call/voiceCall', () => ({ ...jest.requireActual('../call/voiceCall'), useVoiceCalls: () => mockCalls.on }));
type HookOpts = { sid: () => string | null; onPlaced: (s: string) => void; onTurn: (e: unknown) => void; onOver: (s: string | null) => void };
const mockHook: { opts: HookOpts | null } = { opts: null };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: 'idle' }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
});

import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;
let root: Root; let el: HTMLElement;
const born = jest.fn();
const ran = jest.fn();
const flush = async () => { for (let i = 0; i < 6; i++) await act(async () => { await Promise.resolve(); }); };
async function open(h: CustomHarness, slot: Partial<Slot> = {}) {
  await act(async () => {
    root.render(<Playground r={rowOf(h, h.base === 'realtime' ? 'Realtime Harness' : 'Hermes', [], false)} onRan={ran} onBorn={born} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
beforeEach(() => {
  mockConv.send.mockClear(); mockConv.adopt.mockClear(); mockConv.msgs = [];
  mockFeed.made = []; mockFeed.folded = []; mockFeed.ended = 0; mockRecord.mockClear();
  born.mockClear(); ran.mockClear(); mockCalls.on = true; mockHook.opts = null;
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a voice setup’s new task has Start call where the composer is, and no message box', async () => {
  await open(H());
  const start = el.querySelector('.tk-newp .ac-hero [data-testid="call-start"]');
  expect(start?.textContent).toBe('Start call');
  expect(el.querySelector('textarea')).toBeNull();
  expect(el.querySelector('.composer')).toBeNull();
});

test('an open voice task keeps Start call at the conversation’s foot', async () => {
  mockConv.msgs = [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Hello.' }], files: [], status: 'done' }];
  await open(H(), { key: 'sess_1', resume: 'sess_1' });
  expect(el.querySelector('[data-testid="call-start"]')).not.toBeNull();
  expect(el.querySelector('textarea')).toBeNull();
  expect(mockHook.opts!.sid()).toBe('sess_1');                      // Start call goes on in this task
});

test('nothing is sent as text for a voice setup, not even a first request handed over', async () => {
  await open(H(), { first: { input: 'Book a table for two.', send: true } as never });
  expect(mockConv.send).not.toHaveBeenCalled();
});

test('a call placed on a new task makes the task; its turns fold into it; once over, its record is read', async () => {
  await open(H());
  expect(mockHook.opts!.sid()).toBeNull();                          // a new task
  await act(async () => { mockHook.opts!.onPlaced('sess_new'); });
  expect(mockConv.adopt).toHaveBeenCalledWith('sess_new');
  expect(born).toHaveBeenCalledWith('sess_new');
  expect(mockFeed.made).toEqual(['sess_new']);
  mockHook.opts!.onTurn({ type: 'realtime.input_transcript.done', transcript: 'Hi' });
  expect(mockFeed.folded).toHaveLength(1);
  await act(async () => { mockHook.opts!.onOver('sess_new'); });
  await flush();
  expect(mockFeed.ended).toBe(1);
  expect(mockRecord).toHaveBeenCalledWith('sess_new', undefined, expect.any(Function));
});

test('an instance that takes no calls says so in a voice task’s composer place', async () => {
  mockCalls.on = false;
  await open(H());
  expect(el.querySelector('[data-testid="call-off"]')?.textContent).toBe('Calls are turned off on this instance.');
});

test('a text setup keeps its composer, and has no Start call', async () => {
  await open(H({ base: 'hermes' }));
  expect(el.querySelector('.composer textarea')).not.toBeNull();
  expect(el.querySelector('[data-testid="call-start"]')).toBeNull();
});
