/** @jest-environment jsdom */
// A Realtime setup is talked to by voice (Richard 11-30): its task has the call bar in the composer's place and no
// message box, nothing is ever sent for it as text, and a call placed on a new task makes the task (this conversation
// becomes it, the page lists it), with its live turns folded into this conversation and its record read once over.
// Each call picks its realtime model with the text composer's own picker (Richard 12-01), on the task's last call's
// model by default, and each reply's line names the model it was said on. A text setup keeps its composer.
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
const mockTurns = jest.fn(async (): Promise<{ turns: unknown[] }> => ({ turns: [] }));
jest.mock('@/lib/chat', () => ({ loadSessionTurns: () => mockTurns() }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } }, failed: false, retry: jest.fn() }),
  modelAvailability: () => 'yes',
}));
jest.mock('@/lib/providers', () => ({ providerName: (id?: string) => id || '' }));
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
  AgentComposer: ({ left, right, placeholder }: { left?: React.ReactNode; right?: React.ReactNode; placeholder?: string }) => (
    <div className="composer"><textarea aria-label="message" placeholder={placeholder} />{left}{right}</div>),
}), { virtual: true });
const mockCalls = { on: true as boolean | null };
jest.mock('../call/voiceCall', () => ({ ...jest.requireActual('../call/voiceCall'), useVoiceCalls: () => mockCalls.on }));
type HookOpts = { sid: () => string | null; model: () => string; onPlaced: (s: string, m: string) => void; onTurn: (e: unknown) => void; onOver: (s: string | null) => void };
const mockHook: { opts: HookOpts | null; phase: string } = { opts: null, phase: 'idle' };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: mockHook.phase }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
});

import { rowOf } from '../setups';
import { Playground, type Away, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;
let root: Root; let el: HTMLElement;
const born = jest.fn();
const ran = jest.fn();
const over = jest.fn();
const said = jest.fn();          // the open task's model, as the page hears it (its bar and Agent stack name it)
const flush = async () => { for (let i = 0; i < 6; i++) await act(async () => { await Promise.resolve(); }); };
async function open(h: CustomHarness, slot: Partial<Slot> = {}, away: Away | null = null) {
  await act(async () => {
    root.render(<Playground r={rowOf(h, h.base === 'realtime' ? 'Realtime Harness' : 'Hermes', [], false)} onRan={ran} onCallOver={over} onBorn={born} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} onModel={said} away={away} />);
  });
  await flush();
}
beforeEach(() => {
  mockConv.send.mockClear(); mockConv.adopt.mockClear(); mockConv.msgs = [];
  mockFeed.made = []; mockFeed.folded = []; mockFeed.ended = 0; mockRecord.mockClear();
  born.mockClear(); ran.mockClear(); over.mockClear(); said.mockClear(); mockCalls.on = true; mockHook.opts = null; mockHook.phase = 'idle';
  mockTurns.mockReset(); mockTurns.mockResolvedValue({ turns: [] });
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a voice setup’s new task has the text composer, with Start call beside send (Richard 12-02: typed words too)', async () => {
  await open(H());
  const start = el.querySelector('.tk-newp .ac-hero .composer [data-testid="call-start"]');
  expect(start?.getAttribute('aria-label')).toBe('Start call');
  expect(el.querySelector('.composer textarea')?.getAttribute('placeholder')).toBe('Type a message, or call Front desk');
  expect(el.querySelector('.call-bar')).toBeNull();                 // the call bar is for a call, placed or on
});

const picker = () => el.querySelector<HTMLButtonElement>('.pg-opts .nw-pk[aria-haspopup="listbox"]');
const options = () => Array.from(document.querySelectorAll<HTMLButtonElement>('[role="listbox"] [role="option"]'));

test('the bar has the text composer’s model picker at its left: the realtime models, each by its name, and the call goes on the one chosen', async () => {
  await open(H({ additionalHeaders: ['x-tenant'] } as Partial<CustomHarness>));
  const pk = picker()!;
  expect(pk.textContent).toBe('Harness default (gpt-realtime-2.1)');
  expect(pk.getAttribute('aria-label')).toBe('Model for this call: Harness default (gpt-realtime-2.1)');
  expect(el.querySelectorAll('.composer .nw-pk')).toHaveLength(1);              // a call sends no headers: none offered
  await act(async () => { pk.click(); });
  expect(options().map((o) => o.querySelector('b')!.textContent)).toEqual(['Harness default (gpt-realtime-2.1)', 'gpt-realtime-2.1', 'gemini-3.8-live', 'gpt-live-1.2']);
  expect(mockHook.opts!.model()).toBe('');                                      // the setup's own: the call names none
  await act(async () => { options()[2].click(); });
  expect(picker()!.textContent).toBe('gemini-3.8-live');
  expect(mockHook.opts!.model()).toBe('gemini-3.8-live');
});

test('a call on the default comes back on the model it ran on, and its live replies name it', async () => {
  await open(H());
  await act(async () => { mockHook.opts!.onPlaced('sess_new', 'gpt-realtime-2.1'); });
  expect(picker()!.textContent).toBe('gpt-realtime-2.1');
  mockConv.msgs = [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Hello.' }], files: [], status: 'done' }];
  await act(async () => { mockHook.opts!.onTurn({ type: 'response.completed' }); });
  await open(H());
  expect(Array.from(el.querySelectorAll('[data-testid="reply-line"]')).map((x) => x.textContent)).toEqual(['Realtime Harness · gpt-realtime-2.1·Done']);
});

test('an open task’s next call is on its last call’s model, and a task with calls on two models names each reply’s', async () => {
  mockTurns.mockResolvedValue({ turns: [
    { id: 'resp_1', realtime: true, model: 'gpt-realtime-2.1', served_model: 'gpt-realtime-2.1' },
    { id: 'resp_2', realtime: true, model: 'gemini-3.8-live', served_model: 'gemini-3.8-live' },
  ] });
  const reply = (text: string) => ({ role: 'assistant', blocks: [{ kind: 'text', text }], files: [], status: 'done' });
  mockConv.msgs = [{ role: 'user', text: 'The code word?' }, reply('Pineapple.'), { role: 'user', text: 'Spell it.' }, reply('P-I-N-E.')];
  await open(H({ defaultModel: 'gpt-realtime-2.1' }), { key: 'sess_1', resume: 'sess_1' });
  expect(picker()!.textContent).toBe('gemini-3.8-live');
  expect(mockHook.opts!.model()).toBe('gemini-3.8-live');
  expect(Array.from(el.querySelectorAll('[data-testid="reply-line"]')).map((x) => x.textContent))
    .toEqual(['Realtime Harness · gpt-realtime-2.1·Done', 'Realtime Harness · gemini-3.8-live·Done']);
});

// The page's bar ("Realtime Harness · gemini-3.8-live") and its Agent stack named the setup's own model through a call on
// another: they name the open task's latest turn's or call's, the model its replies' lines name.
const lastSaid = () => said.mock.calls[said.mock.calls.length - 1]?.[0];

test('the page names the model of the call on now, from when placing it answers, and of its turns once it is over', async () => {
  mockTurns.mockResolvedValue({ turns: [{ id: 'resp_1', realtime: true, model: 'gemini-3.8-live', served_model: 'gemini-3.8-live' }] });
  mockConv.msgs = [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Hello.' }], files: [], status: 'done' }];
  await open(H({ defaultModel: 'gemini-3.8-live' }), { key: 'sess_1', resume: 'sess_1' });
  expect(lastSaid()).toBe('gemini-3.8-live');
  // a call on gpt-realtime-2.1: named while it rings, before anything is said in it
  mockHook.phase = 'placing';
  await open(H({ defaultModel: 'gemini-3.8-live' }), { key: 'sess_1', resume: 'sess_1' });
  expect(lastSaid()).toBe('gemini-3.8-live');                             // not placed yet: the task's last
  mockHook.phase = 'connecting';
  await act(async () => { mockHook.opts!.onPlaced('sess_1', 'gpt-realtime-2.1'); });
  expect(lastSaid()).toBe('gpt-realtime-2.1');
  // its answer, said: still that model, as its reply's line says
  mockHook.phase = 'live';
  mockConv.msgs = [...mockConv.msgs, { role: 'user', text: 'And now?' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Still here.' }], files: [], status: 'done' }];
  await act(async () => { mockHook.opts!.onTurn({ type: 'response.completed' }); });
  await open(H({ defaultModel: 'gemini-3.8-live' }), { key: 'sess_1', resume: 'sess_1' });
  expect(lastSaid()).toBe('gpt-realtime-2.1');
  expect(Array.from(el.querySelectorAll('[data-testid="reply-line"]')).map((x) => x.textContent))
    .toEqual(['Realtime Harness · gemini-3.8-live·Done', 'Realtime Harness · gpt-realtime-2.1·Done']);
  // hung up: the record, read again, says the same
  mockHook.phase = 'ended';
  mockRecord.mockResolvedValueOnce([{ id: 'resp_1', realtime: true, model: 'gemini-3.8-live' }, { id: 'resp_2', realtime: true, model: 'gpt-realtime-2.1' }] as never);
  await act(async () => { mockHook.opts!.onOver('sess_1'); });
  await flush();
  expect(lastSaid()).toBe('gpt-realtime-2.1');
  // the task closed: the page goes back to the setup's own
  act(() => root.unmount());
  expect(lastSaid()).toBe('');
  root = createRoot(el);
});

test('a call over tells the page which task it was, and a call never placed tells it nothing', async () => {
  await open(H());
  await act(async () => { mockHook.opts!.onOver(null); });
  expect(over).not.toHaveBeenCalled();
  await act(async () => { mockHook.opts!.onOver('sess_1'); });
  expect(over.mock.calls).toEqual([['sess_1']]);
});

test('a task with nothing run yet leaves the page on the setup’s own model', async () => {
  await open(H({ defaultModel: 'gemini-3.8-live' }));
  expect(said).toHaveBeenCalled();
  expect(said.mock.calls.every(([m]) => m === '')).toBe(true);
});

test('a text task names its latest turn’s model to the page, the same way', async () => {
  mockTurns.mockResolvedValue({ turns: [{ id: 'resp_1', _model: 'gpt-5.4' }, { id: 'resp_2', _model: 'gpt-5.5' }] });
  await open(H({ base: 'hermes', defaultModel: 'gpt-5.4' }), { key: 'sess_t', resume: 'sess_t' });
  expect(lastSaid()).toBe('gpt-5.5');
});

test('an open voice task keeps Start call at the conversation’s foot', async () => {
  mockConv.msgs = [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Hello.' }], files: [], status: 'done' }];
  await open(H(), { key: 'sess_1', resume: 'sess_1' });
  expect(el.querySelector('[data-testid="call-start"]')).not.toBeNull();
  expect(el.querySelector('.composer textarea')).not.toBeNull();     // and takes typed words
  expect(mockHook.opts!.sid()).toBe('sess_1');                      // Start call goes on in this task
});

test('nothing is sent as text for a voice setup, not even a first request handed over', async () => {
  await open(H(), { first: { input: 'Book a table for two.', send: true } as never });
  expect(mockConv.send).not.toHaveBeenCalled();
});

test('a call placed on a new task makes the task; its turns fold into it; once over, its record is read', async () => {
  await open(H());
  expect(mockHook.opts!.sid()).toBeNull();                          // a new task
  await act(async () => { mockHook.opts!.onPlaced('sess_new', 'gpt-realtime-2.1'); });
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

test('an instance that takes no calls says so above a voice task’s composer, which still takes typed words', async () => {
  mockCalls.on = false;
  await open(H());
  expect(el.querySelector('[data-testid="call-off"]')?.textContent).toBe('Calls are turned off on this instance.');
  expect(el.querySelector('.composer textarea')).not.toBeNull();
  expect(el.querySelector('[data-testid="call-start"]')).toBeNull();
});

test('a page the browser gives no microphone says how to have one, in the place of Start call', async () => {
  Object.defineProperty(window, 'isSecureContext', { value: false, configurable: true });
  try {
    await open(H());
    expect(el.querySelector('[data-testid="call-nomic"]')?.textContent).toBe('To make calls, open this page over https. Your browser gives it no microphone here.');
    expect(el.querySelector('[data-testid="call-start"]')).toBeNull();
    expect(el.querySelector('.composer textarea')).not.toBeNull();
  } finally { delete (window as unknown as Record<string, unknown>).isSecureContext; }
});

test('a text setup keeps its composer, and has no Start call', async () => {
  await open(H({ base: 'hermes' }));
  expect(el.querySelector('.composer textarea')).not.toBeNull();
  expect(el.querySelector('[data-testid="call-start"]')).toBeNull();
});

// A setup opened by its link from another workspace than the console's (12-01: its page and tasks read, and Start call
// answered "This task or harness is no longer in this workspace.", as if it were deleted): a run goes only to its own
// workspace, so the composer's place says which one, with Switch, and nothing can be placed or sent from here.
test('a setup in another workspace says where it is in the composer’s place, with Switch, for a call and for a message', async () => {
  const switchTo = jest.fn();
  mockConv.msgs = [{ role: 'user', text: 'What time is it?' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'It is noon.' }], files: [], status: 'done' }];
  await open(H(), { key: 'sess_1', resume: 'sess_1' }, { name: 'Default Workspace', switchTo });
  const bar = el.querySelector('[data-testid="ws-away"]');
  expect(bar?.querySelector('span')?.textContent).toBe('This harness is in the Default Workspace. Switch to it to call.');
  expect(el.querySelector('[data-testid="call-start"]')).toBeNull();
  await act(async () => { (bar!.querySelector('button') as HTMLButtonElement).click(); });
  expect(switchTo).toHaveBeenCalledTimes(1);
  await open(H({ base: 'hermes' }), {}, { name: 'Marketing', switchTo });
  expect(el.querySelector('[data-testid="ws-away"] span')?.textContent).toBe('This harness is in the Marketing workspace. Switch to it to run tasks.');
  expect(el.querySelector('.composer textarea')).toBeNull();
  // one the person cannot open is said so, with nothing to switch to
  await open(H(), {}, { name: '' });
  expect(el.querySelector('[data-testid="ws-away"]')?.textContent).toBe('This harness is in a workspace you can’t open.');
  expect(el.querySelector('[data-testid="ws-away"] button')).toBeNull();
});
