/** @jest-environment jsdom */
// The conversation controller (lib/conversation) without fallbacks (Richard 10-19):
// - a task's record that cannot be read writes nothing: the task is not opened empty, a live turn is
//   not wiped or ended, and the page is told (loadFailed, reload) instead;
// - a state the record says is live (queued too), or one this console does not know, is never "done";
// - a turn's end is never left to a timer: it is read from the record when its own stream ends before
//   it, when the setup's feed comes up again, and when the workspace watch reports the task's end;
// - one live feed per setup in a tab: a delta drawn from it lands once.
import type { Root } from 'react-dom/client';
import type { BusMsg, BusState, SessionTurn, StreamHandlers, StreamOpts } from './chat';
import type { FeedFrame } from './workspace-feed';

const mockChat = {
  load: jest.fn(),
  stream: jest.fn(),
  bus: [] as { harness: string; onMsg: (m: BusMsg) => void; onState?: (s: BusState) => void; stop: jest.Mock }[],
};
jest.mock('@/lib/chat', () => ({
  loadSessionTurns: (...a: unknown[]) => mockChat.load(...a),
  streamResponse: (...a: unknown[]) => mockChat.stream(...a),
  cancelSession: jest.fn(async () => ({ cancelled: true, status: 'cancelled' })),
  subscribeHarnessEvents: (harness: string, onMsg: (m: BusMsg) => void, onState?: (s: BusState) => void) => {
    const stop = jest.fn();
    mockChat.bus.push({ harness, onMsg, onState, stop });
    return stop;
  },
}));
const mockFeed = { frames: new Set<(f: FeedFrame) => void>() };
jest.mock('@/lib/workspace-feed', () => ({
  subscribeWorkspaceFeed: (f: (x: FeedFrame) => void) => { mockFeed.frames.add(f); return () => { mockFeed.frames.delete(f); }; },
}));
jest.mock('@/lib/analytics', () => ({ track: jest.fn() }));
jest.mock('@/lib/harness', () => ({ oobById: () => null }));
jest.mock('@/lib/workspace', () => ({ getCurrentWorkspaceRef: () => ({ id: 'ws.a' }) }));
jest.mock('@/lib/feed-turns', () => ({ emitFeedTurn: jest.fn() }));

import type * as Conversation from './conversation';
import type { AsstMsg, Msg } from './conversation';

// each test reads the controller from a fresh module registry (its store, feeds and settlers are
// module state), and React with it, so the renderer and the hooks share one React
let C: typeof Conversation;
let act: (f: () => unknown) => Promise<void>;
let createRoot: (c: Element) => Root;

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const turn = (over: Partial<SessionTurn> & Record<string, unknown> = {}): SessionTurn =>
  ({ id: 'r1', status: 'completed', user: 'hi', assistant: 'Hello there', tools: [], files: [], ...over } as SessionTurn);
const record = (turns: SessionTurn[], last = turns.length ? turns[turns.length - 1].id : null) => ({ turns, lastResponseId: last });
const textOf = (m: Msg | undefined) => (m && m.role === 'assistant' ? (m as AsstMsg).blocks.map((b) => (b.kind === 'text' ? b.text : '')).join('') : '');
const lastA = (sid: string) => [...C.getConvState(sid).msgs].reverse().find((m) => m.role === 'assistant') as AsstMsg | undefined;
const tick = async (ms = 0) => {
  await act(async () => { await jest.advanceTimersByTimeAsync(ms); });
  for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); });
};

let api: ReturnType<typeof Conversation.useConversationTurn>;
let root: Root;
let el: HTMLDivElement;
let n = 0;
let missing: jest.Mock;
function Conv({ sid, harness = 'h1' }: { sid: string | null; harness?: string }) {
  api = C.useConversationTurn({ harnessId: harness, sessionId: sid, target: { name: 'Helper', backend: 'claude' }, onRan: () => {}, onMissing: missing });
  return null;
}
function Bus({ harness, onActivity }: { harness: string; onActivity?: () => void }) { C.useHarnessBus(harness, onActivity); return null; }
async function render(node: React.ReactNode) {
  await act(async () => { root.render(node); });
  await tick();
}
/** a fresh task id per test: the store is module-level */
const sidNew = () => `s${++n}`;

beforeEach(() => {
  jest.useFakeTimers({ doNotFake: ['queueMicrotask', 'nextTick', 'setImmediate'] });
  mockChat.load.mockReset();
  mockChat.stream.mockReset();
  mockChat.bus = [];
  missing = jest.fn();
  jest.resetModules();
  act = require('react').act;
  createRoot = require('react-dom/client').createRoot;
  C = require('./conversation');
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  el.remove();
  jest.useRealTimers();
});

describe('a voice call on the setup’s live feed', () => {
  test('its start and end move the task’s state and the list, and draw nothing in the conversation', async () => {
    const sid = sidNew(), onActivity = jest.fn();
    mockChat.load.mockResolvedValue({ turns: [turn()], lastResponseId: 'r1' });
    await render(<><Bus harness="h1" onActivity={onActivity} /><Conv sid={sid} /></>);
    const drawn = C.getConvState(sid).msgs.length, prev = C.getConvState(sid).prevId;
    const say = (type: string, replay = false) => act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'hrrt_1', replay, event: { type, realtime: true, response_id: 'hrrt_1' } } as never); });
    // connected in the middle of the call: its start is history, and its end comes as it happens
    await say('harness.turn.started', true);
    expect(C.feedTurnOf(sid)?.on).toBe(true);
    await say('response.completed');
    expect(C.feedTurnOf(sid)?.on).toBe(false);
    expect(onActivity).toHaveBeenCalledTimes(2);
    expect(C.getConvState(sid).msgs).toHaveLength(drawn);
    expect(C.getConvState(sid).prevId).toBe(prev);
  });
});

describe('a branch (issue #477)', () => {
  test('a turn the record says was imported reads imported, both halves of it; any other does not', () => {
    const { msgs } = C.msgsFromTurns([turn({ imported: true }), turn({ id: 'r2' })]);
    expect(msgs.map((m) => m.imported)).toEqual([true, true, undefined, undefined]);
  });

  test('the message sent with branchFrom asks for a branch from that response, and names no session', async () => {
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r9'); h.onSession?.('s-new'); h.onDone?.('completed', {}); return 'r9'; });
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Try another way', [], { branchFrom: 'r2' }); });
    const opts = mockChat.stream.mock.calls[0][0] as StreamOpts;
    expect(opts.previousResponseId).toBe('r2');
    expect(opts.branch).toBe(true);
    expect(opts.sessionHint).toBeFalsy();
  });

  test('a message sent without it never asks for one', async () => {
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r9'); h.onSession?.('s-new'); h.onDone?.('completed', {}); return 'r9'; });
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Hello'); });
    expect((mockChat.stream.mock.calls[0][0] as StreamOpts).branch).toBeUndefined();
  });

  test('the turn after the branch continues the branch: its own response, no branch', async () => {
    // the stream stays open across a render, as a real one does: the conversation moves onto its
    // session between the session's arrival and the end of the turn
    let handlers: StreamHandlers = {};
    let end: (id: string) => void = () => {};
    mockChat.stream.mockImplementationOnce((_o: StreamOpts, h: StreamHandlers) => {
      handlers = h; h.onCreated?.('r9'); h.onSession?.('s-new');
      return new Promise((r) => { end = r; });
    }).mockImplementation(async () => 'r10');
    mockChat.load.mockResolvedValue(record([]));
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Try another way', [], { branchFrom: 'r2' }); });
    await tick();
    await act(async () => { handlers.onDone?.('completed', {}); end('r9'); });
    await tick();
    await act(async () => { await api.send('And then?'); });
    const opts = mockChat.stream.mock.calls[1][0] as StreamOpts;
    expect(opts.previousResponseId).toBe('r9');
    expect(opts.branch).toBeUndefined();
    expect(opts.sessionHint).toBe('s-new');
  });
});

describe('a branch the server would not make', () => {
  const refuse = (status: number, code: string, message: string) => mockChat.stream.mockImplementation(async () => {
    throw Object.assign(new Error(message), { status, code });
  });
  const lastText = () => {
    const a = [...api.msgs].reverse().find((m) => m.role === 'assistant') as AsstMsg;
    return a.blocks.map((b) => (b.kind === 'text' ? b.text : '')).join('');
  };
  test('a reply that can’t be branched is said in plain words, with where to go instead, never the server’s jargon', async () => {
    refuse(409, 'branch_unavailable', 'This response has no restorable checkpoint.');
    await render(<Conv sid={null} />);
    let took: boolean | undefined;
    await act(async () => { took = await api.send('Try another way', [], { branchFrom: 'r2' }); });
    expect(took).toBe(false);
    expect(lastText()).toContain(C.BRANCH_REFUSED);
    expect(lastText()).not.toMatch(/checkpoint|response/i);
    expect((api.msgs[api.msgs.length - 1] as AsstMsg).status).toBe('failed');
  });
  test('a folder that is a repository is named, with what to do, never to try the same reply again', async () => {
    // the sentence as gateway/app.py has it (_BRANCH_INCOMPLETE)
    refuse(409, 'branch_unavailable', "This point can't be branched: a folder in it is a Git repository of its own. "
      + 'Branch from a response before that folder was made.');
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Try another way', [], { branchFrom: 'r2' }); });
    expect(lastText()).toContain(C.BRANCH_OWN_REPOSITORY);
    expect(lastText()).not.toMatch(/point|response|try again/i);
  });
  test('the task it goes on from out of reach (404) says so', async () => {
    refuse(404, 'session_not_found', 'No session with that id.');
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Try another way', [], { branchFrom: 'r2' }); });
    expect(lastText()).toContain(C.BRANCH_SOURCE_GONE);
    expect(lastText()).not.toContain('session');
  });
  test('any other refusal of a branch keeps the server’s sentence, and an ordinary message is never read as a branch', async () => {
    refuse(429, 'one_at_a_time', 'One task at a time on this harness. Try again when it ends.');
    await render(<Conv sid={null} />);
    await act(async () => { await api.send('Try another way', [], { branchFrom: 'r2' }); });
    expect(lastText()).toContain('One task at a time on this harness.');
    refuse(409, 'branch_unavailable', 'A server sentence.');
    await act(async () => { await api.send('Hello'); });
    expect(lastText()).toContain('A server sentence.');
    expect(C.branchRefusal(undefined, 404, 'branch_unavailable')).toBe('');
  });
});

describe('a turn’s state as the record says it', () => {
  test.each(['queued', 'starting', 'running', 'in_progress'])('%s is live: running', (s) => {
    expect(C.turnStatus(s)).toBe('running');
    expect(C.msgsFromTurns([turn({ status: s })]).running).toBe(true);
  });
  test.each(['', 'paused_for_review', undefined])('a state this console does not know (%p) is never done', (s) => {
    expect(C.turnStatus(s)).toBe('running');
    expect(C.msgsFromTurns([turn({ status: s as string })]).running).toBe(true);
  });
  test.each([['completed', 'done'], ['done', 'done'], ['failed', 'failed'], ['error', 'failed'], ['cancelled', 'cancelled'],
    ['incomplete', 'incomplete'], ['max_turns', 'incomplete'], ['timeout', 'incomplete']])('%s is %s', (s, want) => {
    expect(C.turnStatus(s)).toBe(want);
    expect(C.msgsFromTurns([turn({ status: s })]).running).toBe(false);
  });
});

describe('opening a task', () => {
  test('a record that cannot be read writes nothing and says so; Try again reads it', async () => {
    const sid = sidNew();
    mockChat.load.mockRejectedValue(new Error('503'));
    await render(<Conv sid={sid} />);
    expect(api.loading).toBe(true);
    await tick(1000);                                   // the one quiet second try
    expect(mockChat.load).toHaveBeenCalledTimes(2);
    expect(api.loading).toBe(false);
    expect(api.loadFailed).toBe(true);
    expect(C.getConvState(sid)).toMatchObject({ msgs: [], loaded: false });
    // nothing is sent onto a task whose record is not known
    await expect(act(async () => api.send('next'))).resolves.toBe(false);
    expect(mockChat.stream).not.toHaveBeenCalled();
    mockChat.load.mockReset();
    mockChat.load.mockResolvedValue(record([turn()]));
    await act(async () => { api.reload(); });
    await tick();
    expect(api.loadFailed).toBe(false);
    expect(textOf(lastA(sid))).toBe('Hello there');
    expect(C.getConvState(sid)).toMatchObject({ loaded: true, busy: false, prevId: 'r1' });
  });

  test('a task running here keeps its live turn when the read fails: not wiped, not ended', async () => {
    const sid = sidNew();
    const live: Msg[] = [{ role: 'user', text: 'go' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Working on it' }], files: [], status: 'running' }];
    C.convStore.seed(sid, { msgs: live, busy: true, prevId: 'r0', firstTurn: false, loaded: true });
    mockChat.load.mockRejectedValue(new Error('network'));
    await render(<Conv sid={sid} />);
    await tick(1000);
    expect(api.loadFailed).toBe(true);
    expect(C.getConvState(sid)).toMatchObject({ msgs: live, busy: true, prevId: 'r0' });
  });

  test('a deleted task (404) is let go of, nothing written', async () => {
    const sid = sidNew();
    mockChat.load.mockResolvedValue({ turns: [], lastResponseId: null, missing: true });
    await render(<Conv sid={sid} />);
    expect(missing).toHaveBeenCalledWith(sid);
    expect(api.loadFailed).toBe(false);
    expect(C.getConvState(sid).loaded).toBe(false);
  });

  test('a queued turn opens as running: busy, never drawn done', async () => {
    const sid = sidNew();
    mockChat.load.mockResolvedValue(record([turn({ status: 'queued', assistant: '' })]));
    await render(<Conv sid={sid} />);
    expect(C.getConvState(sid).busy).toBe(true);
    expect(lastA(sid)?.status).toBe('running');
  });
});

describe('a turn’s end, from its record, never on a timer', () => {
  async function openRunning() {
    const sid = sidNew();
    mockChat.load.mockResolvedValue(record([turn({ status: 'running', assistant: '' })]));
    await render(<><Conv sid={sid} /><Bus harness="h1" /></>);
    expect(C.getConvState(sid).busy).toBe(true);
    mockChat.load.mockReset();
    return sid;
  }

  test('a busy conversation reads nothing on its own, however long it waits', async () => {
    await openRunning();
    await tick(120_000);
    expect(mockChat.load).not.toHaveBeenCalled();
  });

  test('the harness’s feed coming up again: one read, and an ended turn settles from it', async () => {
    const sid = await openRunning();
    mockChat.load.mockResolvedValue(record([turn({ assistant: 'All done' })]));
    await act(async () => { mockChat.bus[0].onState?.('down'); mockChat.bus[0].onState?.('up'); });
    await tick();
    expect(mockChat.load).toHaveBeenCalledTimes(1);
    expect(C.getConvState(sid).busy).toBe(false);
    expect(textOf(lastA(sid))).toBe('All done');
  });

  test('the feed up again while the turn still runs: one read, nothing changes', async () => {
    const sid = await openRunning();
    mockChat.load.mockResolvedValue(record([turn({ status: 'running', assistant: '' })]));
    await act(async () => { mockChat.bus[0].onState?.('up'); });
    await tick(10_000);
    expect(mockChat.load).toHaveBeenCalledTimes(1);
    expect(C.getConvState(sid).busy).toBe(true);
  });

  test('the workspace feed’s end frame for this task: read after a beat, again while the record lags', async () => {
    const sid = await openRunning();
    mockChat.load.mockResolvedValueOnce(record([turn({ status: 'running', assistant: '' })]))
      .mockResolvedValueOnce(record([turn({ assistant: 'Finished' })]));
    const end = (session_id: string) => act(async () => {
      mockFeed.frames.forEach((f) => f({ session_id, harness_id: 'h1', workspace: 'ws.a', member: '', type: 'response.completed', status: 'completed', at: 1 }));
    });
    await end('someone-else');
    await tick(10_000);
    expect(mockChat.load).not.toHaveBeenCalled();
    await end(sid);
    await tick(999);
    expect(mockChat.load).not.toHaveBeenCalled();   // the setup's feed gets a beat to deliver it first
    await tick(1);
    expect(mockChat.load).toHaveBeenCalledTimes(1);
    expect(C.getConvState(sid).busy).toBe(true);
    await tick(1000);
    expect(mockChat.load).toHaveBeenCalledTimes(2);
    expect(C.getConvState(sid).busy).toBe(false);
    expect(textOf(lastA(sid))).toBe('Finished');
  });

  test('the end frame after the harness’s feed already ended the turn reads nothing', async () => {
    const sid = await openRunning();
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r1', event: { type: 'response.completed', response: {} } }); });
    expect(C.getConvState(sid).busy).toBe(false);
    mockFeed.frames.forEach((f) => f({ session_id: sid, harness_id: 'h1', workspace: 'ws.a', member: '', type: 'response.completed', status: 'completed', at: 1 }));
    // (the settled read for the turn's figures, which follows any end, waits 2.5 s: not this)
    await tick(2000);
    expect(mockChat.load).not.toHaveBeenCalled();
  });
});

describe('a page opened in the middle of an answer', () => {
  // the record is written every second or so, and the feed sends the turn's earlier events again before the live ones
  const word = (n: number) => ({ type: 'response.output_text.delta', sequence_number: n + 1, delta: `word${n} ` });
  const said = (a: number, b: number) => Array.from({ length: b - a + 1 }, (_, i) => `word${a + i} `).join('');
  const words = (sid: string) => [...textOf(lastA(sid)).matchAll(/word(\d+)/g)].map((x) => Number(x[1]));
  const upTo = (n: number) => Array.from({ length: n }, (_, i) => i + 1);
  const send = (sid: string, event: object, replay = false, rid = 'r1') =>
    act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: rid, event, ...(replay ? { replay: true } : {}) } as never); });
  const running = (to: number) => record([turn({ status: 'in_progress', assistant: said(1, to) })]);
  const whole = (to: number) => record([turn({ assistant: said(1, to), elapsed: to, completed_at: 1793000000 })]);
  /** opens the page; the record's answer comes when the test gives it */
  async function open() {
    const sid = sidNew();
    let give: (x: unknown) => void = () => {};
    mockChat.load.mockImplementationOnce(() => new Promise((ok) => { give = ok; }));
    await render(<><Bus harness="h1" /><Conv sid={sid} /></>);
    return { sid, give: async (x: unknown) => { await act(async () => { give(x); }); await tick(); } };
  }
  /** the turn's start and its first `to` words, as the feed sends them again */
  async function again(sid: string, to: number, from = 0) {
    await send(sid, { type: 'harness.turn.started' }, true);
    if (from === 0) for (const [n, type] of ['response.created', 'response.in_progress'].entries()) await send(sid, { type, sequence_number: n }, true);
    for (let n = Math.max(1, from); n <= to; n++) await send(sid, word(n), true);
  }
  const end = (sid: string, n: number) => send(sid, { type: 'response.completed', sequence_number: n, response: {} });

  test('what was said between the record and the feed is there while it answers', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 7);                                 // 5 to 7 are not in the record yet
    await tick(50);
    expect(words(sid)).toEqual(upTo(7));
    await send(sid, word(8));
    expect(words(sid)).toEqual(upTo(8));
    expect(C.getConvState(sid).busy).toBe(true);
  });

  test('pieces that come before the record are there too', async () => {
    const { sid, give } = await open();
    await again(sid, 5);
    await send(sid, word(6));
    await send(sid, word(7));
    await give(running(4));
    expect(words(sid)).toEqual(upTo(7));
    await send(sid, word(8));
    expect(words(sid)).toEqual(upTo(8));
  });

  test('nothing is there twice: a piece sent again and live, and the feed connected again', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 6);
    await send(sid, word(6));                            // on its way to this page as the earlier ones were sent again
    await send(sid, word(7));
    mockChat.load.mockResolvedValue(running(7));
    await again(sid, 9);                                 // 8 and 9 were said while the feed was down
    await tick(50);
    expect(words(sid)).toEqual(upTo(9));
    await send(sid, word(10));
    expect(words(sid)).toEqual(upTo(10));
  });

  test('an earlier piece that comes a second time is not drawn again', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 6);
    await tick(50);
    await send(sid, word(4));
    await send(sid, word(7));
    expect(words(sid)).toEqual(upTo(7));
  });

  test('the feed connected again without the turn’s start: what this page followed already goes on', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 6);
    await tick(50);
    mockChat.load.mockResolvedValue(running(7));
    await again(sid, 8, 7);                              // the server has the seventh word on, and no start any more
    await tick(50);
    expect(words(sid)).toEqual(upTo(8));
    await send(sid, word(9));
    expect(words(sid)).toEqual(upTo(9));
  });

  test('the record’s text stays until the feed has sent as much again', async () => {
    const { sid, give } = await open();
    await give(running(6));
    await again(sid, 3);
    await tick(50);
    expect(words(sid)).toEqual(upTo(6));
  });

  test('a tool step among the pieces is drawn once, by its name and with its result', async () => {
    const { sid, give } = await open();
    await give(running(1));
    await again(sid, 1);
    await send(sid, { type: 'response.output_item.added', sequence_number: 3, output_index: 1, item: { type: 'function_call', name: 'bash', call_id: 'c1' } }, true);
    await send(sid, { type: 'response.function_call_arguments.done', sequence_number: 4, output_index: 1, arguments: '{}' }, true);
    await send(sid, { type: 'response.output_item.added', sequence_number: 5, output_index: 2, item: { type: 'function_call_output', call_id: 'c1', output: 'ok' } });
    const steps = lastA(sid)?.blocks.flatMap((b) => (b.kind === 'tools' ? b.steps : []));
    expect(steps).toHaveLength(1);
    expect(steps?.[0]).toMatchObject({ name: 'bash', result: 'ok' });
  });

  test('the start is not on the server any more: the live pieces are drawn, and the whole answer once it has ended', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 6, 5);                              // sent again from the fifth word on: not known whole
    await tick(50);
    expect(words(sid)).toEqual(upTo(4));
    await send(sid, word(7));
    expect(words(sid)).toEqual([1, 2, 3, 4, 7]);
    mockChat.load.mockResolvedValue(whole(7));
    await end(sid, 9);
    await tick(2500);                                    // the settled read
    expect(words(sid)).toEqual(upTo(7));
    expect(lastA(sid)?.elapsed).toBe(7);
  });

  test('a piece that got lost on the way: the whole answer once it has ended', async () => {
    const { sid, give } = await open();
    await give(running(4));
    await again(sid, 5);
    await tick(50);
    await send(sid, word(7));
    await send(sid, word(8));
    expect(words(sid)).toEqual([1, 2, 3, 4, 5, 7, 8]);
    mockChat.load.mockResolvedValue(whole(8));
    await end(sid, 10);
    await tick(2500);
    expect(words(sid)).toEqual(upTo(8));
  });

  test('within the last words: it ended while the record was on its way', async () => {
    const { sid, give } = await open();
    await again(sid, 9);
    await send(sid, word(10));
    await end(sid, 12);
    mockChat.load.mockResolvedValue(whole(10));
    await give(running(8));                              // read before the end, here after it
    await tick(1000);
    expect(C.getConvState(sid).busy).toBe(false);
    expect(lastA(sid)?.status).toBe('done');
    expect(words(sid)).toEqual(upTo(10));
  });

  describe('another server takes the turn over in the middle', () => {
    // It counts its events from 0 again, for the same answer, without a response.created, and opens items of its own.
    const item = (n: number, id: string, oi = 0) => ({ type: 'response.output_item.added', sequence_number: n, output_index: oi, item: { type: 'message', id } });
    const part = (n: number, id: string, oi = 0) => ({ type: 'response.content_part.added', sequence_number: n, output_index: oi, item_id: id });
    const says = (n: number, id: string, delta: string, oi = 0) => ({ type: 'response.output_text.delta', sequence_number: n, output_index: oi, item_id: id, delta });
    /** the new count, from word `a` to word `b` */
    const count = (id: string, a: number, b: number) =>
      [item(0, id), part(1, id), ...Array.from({ length: b - a + 1 }, (_, i) => says(i + 2, id, `word${a + i} `))];
    const steps = (sid: string) => lastA(sid)?.blocks.flatMap((b) => (b.kind === 'tools' ? b.steps : [])) ?? [];
    async function followed(to: number) {
      const { sid, give } = await open();
      await give(running(Math.min(4, to)));
      await again(sid, to);
      await tick(50);
      expect(words(sid)).toEqual(upTo(to));
      return sid;
    }
    const all = async (sid: string, evs: object[], replay = false) => { for (const e of evs) await send(sid, e, replay); };

    test('it goes on: each piece is drawn as it comes', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 7));
      expect(words(sid)).toEqual(upTo(7));
      await send(sid, says(3, 'm2', 'word8 '));
      expect(words(sid)).toEqual(upTo(8));
      await send(sid, says(4, 'm2', 'word9 '));             // past the old count's numbers too
      await send(sid, says(5, 'm2', 'word10 '));
      await send(sid, says(6, 'm2', 'word11 '));
      await send(sid, says(7, 'm2', 'word12 '));
      await send(sid, says(8, 'm2', 'word13 '));
      expect(words(sid)).toEqual(upTo(13));
    });
    test('it says the last words once more: they are there once', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 5, 6));
      expect(words(sid)).toEqual(upTo(6));
      await send(sid, says(4, 'm2', 'word7 '));
      expect(words(sid)).toEqual(upTo(7));
      expect(textOf(lastA(sid))).toBe(said(1, 7));
    });
    test('it says all of it once more', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 1, 8));
      expect(textOf(lastA(sid))).toBe(said(1, 8));
    });
    test('a new piece that only begins like the last one is whole', async () => {
      const sid = await followed(3);
      await send(sid, { type: 'response.output_text.delta', sequence_number: 5, output_index: 0, delta: 'a' });
      await all(sid, [item(0, 'm2'), part(1, 'm2'), says(2, 'm2', 'and')]);
      expect(textOf(lastA(sid))).toBe(said(1, 3) + 'aand');
    });
    test('its first events hold what the old ones held: it is known all the same', async () => {
      const { sid, give } = await open();
      await give(running(0));
      await send(sid, { type: 'harness.turn.started' }, true);
      const first = { type: 'response.created', sequence_number: 0 };
      const word1 = { type: 'response.output_text.delta', sequence_number: 1, output_index: 0, delta: 'word1 ' };
      await all(sid, [first, word1], true);
      await tick(50);
      await all(sid, [first, word1, says(2, 'm2', 'word2 ')]);
      expect(words(sid)).toEqual([1, 2]);
      mockChat.load.mockResolvedValue(whole(3));
      await end(sid, 3);
      await tick(2500);
      expect(words(sid)).toEqual([1, 2, 3]);
    });
    test('number 0 once more is another count, even when it holds the same and the next ones are lost', async () => {
      const { sid, give } = await open();
      await give(running(0));
      await again(sid, 1);
      await tick(50);
      await all(sid, [{ type: 'response.created', sequence_number: 0 }, says(5, 'm2', 'word1 '), says(6, 'm2', 'word2 ')]);
      expect(words(sid)).toEqual([1, 2]);
    });
    test('its first events did not arrive: the pieces after them are drawn', async () => {
      const sid = await followed(6);
      await send(sid, says(3, 'm2', 'word7 '));
      await send(sid, says(4, 'm2', 'word8 '));
      expect(words(sid)).toEqual(upTo(8));
    });
    test('and a third takes over from it', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 6, 8));
      await all(sid, count('m3', 8, 10));
      expect(words(sid)).toEqual(upTo(10));
      await send(sid, says(4, 'm3', 'word10 '));            // the same piece on its way twice
      await send(sid, says(5, 'm3', 'word11 '));
      expect(words(sid)).toEqual(upTo(11));
    });
    test('what was said between the two is there once it has ended', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 8, 9));
      expect(words(sid)).toEqual([1, 2, 3, 4, 5, 6, 8, 9]);
      mockChat.load.mockResolvedValue(whole(9));
      await end(sid, 4);
      await tick(2500);
      expect(words(sid)).toEqual(upTo(9));
    });
    test('stopped after it: the record’s answer, and it reads as stopped', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 8, 9));
      mockChat.load.mockResolvedValue(record([turn({ status: 'cancelled', assistant: said(1, 9), elapsed: 9 })]));
      await send(sid, { type: 'response.failed', reason: 'cancelled', response: { status: 'cancelled' } });   // without a number
      expect(lastA(sid)?.status).toBe('cancelled');
      await tick(2500);
      expect(words(sid)).toEqual(upTo(9));
      expect(lastA(sid)?.status).toBe('cancelled');
    });
    test('the page is opened after it: both counts come from the feed', async () => {
      const { sid, give } = await open();
      await give(running(4));
      await again(sid, 6);
      await all(sid, count('m2', 6, 8), true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(8));
      await send(sid, says(5, 'm2', 'word9 '));
      expect(words(sid)).toEqual(upTo(9));
    });
    test('the page is opened after two of them, before the record comes', async () => {
      const { sid, give } = await open();
      await again(sid, 4);
      await all(sid, count('m2', 5, 6), true);
      await all(sid, count('m3', 7, 8), true);
      await give(running(2));
      expect(words(sid)).toEqual(upTo(8));
    });
    test('a piece lost on the way comes with the feed’s next connection', async () => {
      const sid = await followed(6);
      await all(sid, [item(0, 'm2'), part(1, 'm2'), says(3, 'm2', 'word8 ')]);
      expect(words(sid)).toEqual([1, 2, 3, 4, 5, 6, 8]);
      mockChat.load.mockResolvedValue(running(6));
      await again(sid, 6);
      await all(sid, count('m2', 7, 9), true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(9));
    });
    // after it, a server that has only the new count sends that again from its 0
    test('the feed connects again with the new count alone: new words at once, and the start stays', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 8));
      mockChat.load.mockResolvedValue(running(8));
      await all(sid, [says(0, 'm2', 'word7 '), says(1, 'm2', 'word8 '), says(2, 'm2', 'word9 ')], true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(9));
      await send(sid, says(3, 'm2', 'word10 '));
      expect(words(sid)).toEqual(upTo(10));
    });
    test('the same, sent with the turn’s start before it', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 8));
      mockChat.load.mockResolvedValue(running(8));
      await send(sid, { type: 'harness.turn.started' }, true);
      await all(sid, [says(0, 'm2', 'word7 '), says(1, 'm2', 'word8 ')], true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(8));
      await send(sid, says(2, 'm2', 'word9 '));
      expect(words(sid)).toEqual(upTo(9));
    });
    // the new count's start, from a server that sends one, and its words `a` to `b`
    const created = (a: number, b: number) => [{ type: 'response.created', sequence_number: 0 }, ...Array.from({ length: b - a + 1 }, (_, i) => says(i + 1, 'm2', `word${a + i} `))];
    test.each([false, true])('the feed connects again with the new count alone and its response.created (the turn’s start first: %s)', async (start) => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 8));
      mockChat.load.mockResolvedValue(running(8));
      if (start) await send(sid, { type: 'harness.turn.started' }, true);
      await all(sid, created(7, 18), true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(18));
      mockChat.load.mockResolvedValue(whole(20));             // 19 and 20 did not reach this page
      await end(sid, 13);
      await tick(2500);
      expect(words(sid)).toEqual(upTo(20));
    });
    test('the same with a text piece as its number 0: what was said while the feed was down is there at once', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 8));
      mockChat.load.mockResolvedValue(running(8));
      await send(sid, { type: 'harness.turn.started' }, true);
      await all(sid, [says(0, 'm2', 'word7 '), says(1, 'm2', 'word8 '), says(2, 'm2', 'word9 ')], true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(9));
    });
    describe('in a tab that was open before the turn began', () => {
      const go = (sid: string, e: object, replay = false) => send(sid, e, replay, 'r2');
      async function watching() {
        const sid = sidNew();
        mockChat.load.mockResolvedValue(record([turn()]));
        await render(<><Bus harness="h1" /><Conv sid={sid} /></>);
        await go(sid, { type: 'harness.turn.started', user_text: 'next' });
        for (let n = 1; n <= 6; n++) await go(sid, word(n));
        expect(words(sid)).toEqual(upTo(6));
        return sid;
      }
      async function ended(sid: string, n: number, to: number) {
        mockChat.load.mockResolvedValue(record([turn(), turn({ id: 'r2', user: 'next', assistant: said(1, to), elapsed: 9 })]));
        await go(sid, { type: 'response.completed', sequence_number: n, response: {} });
        await tick(2500);
        expect(words(sid)).toEqual(upTo(to));
      }
      test('the feed connects again with a later count alone: the record’s answer once it has ended', async () => {
        const sid = await watching();
        await go(sid, { type: 'harness.turn.started' }, true);
        for (const e of created(8, 18)) await go(sid, e, true);
        await tick(50);
        expect(words(sid)).toEqual([...upTo(6), ...upTo(18).slice(7)]);
        await ended(sid, 12, 18);
      });
      test('another server takes over and says the last words once more: they are there once, also after the feed connects again', async () => {
        const sid = await watching();
        for (const e of count('m2', 5, 8)) await go(sid, e);
        expect(words(sid)).toEqual(upTo(8));
        await go(sid, { type: 'harness.turn.started' }, true);
        for (const e of count('m2', 5, 11)) await go(sid, e, true);
        await tick(50);
        await go(sid, says(9, 'm2', 'word12 '));
        expect(words(sid)).toEqual(upTo(12));
        await ended(sid, 10, 14);
      });
      test('the feed connects again, and then another server takes over: the record’s answer once it has ended', async () => {
        const sid = await watching();
        await go(sid, { type: 'harness.turn.started' }, true);
        for (const e of [{ type: 'response.created', sequence_number: 0 }, { type: 'response.in_progress', sequence_number: 1 }, ...upTo(6).map(word)]) await go(sid, e, true);
        await tick(50);
        for (const e of count('m2', 8, 9)) await go(sid, e);
        expect(words(sid)).toEqual([...upTo(6), 8, 9]);
        await ended(sid, 4, 9);
      });
    });
    test('the first turn of an empty task, its count begun without response.created: each word once, and the record’s answer once it has ended', async () => {
      const sid = sidNew();
      mockChat.load.mockResolvedValue(record([]));
      await render(<><Bus harness="h1" /><Conv sid={sid} /></>);
      expect(lastA(sid)).toBeUndefined();
      await send(sid, { type: 'harness.turn.started', user_text: 'first' });
      const evs = count('m1', 1, 5);
      for (const [i, e] of evs.entries()) { await send(sid, e); expect(words(sid)).toEqual(upTo(Math.max(0, i - 1))); }
      mockChat.load.mockResolvedValue(whole(7));              // 6 and 7 did not reach this page
      await end(sid, 9);
      await tick(2500);
      expect(words(sid)).toEqual(upTo(7));
      expect(C.getConvState(sid).msgs.filter((m) => m.role === 'assistant')).toHaveLength(1);
    });
    test('the page is opened after it, and the feed has the new count alone', async () => {
      const { sid, give } = await open();
      await give(running(8));
      await send(sid, { type: 'harness.turn.started' }, true);
      await all(sid, created(7, 18), true);
      await tick(50);
      expect(words(sid)).toEqual(upTo(18));
      await send(sid, says(13, 'm2', 'word19 '));
      expect(words(sid)).toEqual(upTo(19));
    });
    describe.each([[true, 'with'], [false, 'without']])('the page is opened after it, and the new count comes alone, as it began, %s the turn’s start before it (%s)', (start) => {
      async function sent(sid: string) {
        if (start) await send(sid, { type: 'harness.turn.started' }, true);
        await all(sid, count('m2', 7, 18), true);
        await tick(50);
      }
      test('what was said between the record and the first live word is there', async () => {
        const { sid, give } = await open();
        await give(running(8));
        await sent(sid);
        expect(words(sid)).toEqual(upTo(18));
        await send(sid, says(14, 'm2', 'word19 '));
        expect(words(sid)).toEqual(upTo(19));
        mockChat.load.mockResolvedValue(whole(21));           // 20 and 21 did not reach this page
        await end(sid, 17);
        await tick(2500);
        expect(words(sid)).toEqual(upTo(21));
      });
      test('the record comes after it', async () => {
        const { sid, give } = await open();
        await sent(sid);
        await send(sid, says(14, 'm2', 'word19 '));
        await give(running(8));
        expect(words(sid)).toEqual(upTo(19));
      });
      test('the record is ahead of it', async () => {
        const { sid, give } = await open();
        await give(running(20));
        await sent(sid);
        for (const n of [19, 20, 21]) await send(sid, says(n - 5, 'm2', `word${n} `));
        expect(words(sid)).toEqual(upTo(21));
      });
      test('its first word is the answer’s first, too', async () => {
        const { sid, give } = await open();
        await give(record([turn({ status: 'in_progress', assistant: 'word1 word2 word3 ' })]));
        if (start) await send(sid, { type: 'harness.turn.started' }, true);
        await all(sid, [item(0, 'm2'), part(1, 'm2'), says(2, 'm2', 'word1 '), says(3, 'm2', 'word5 '), says(4, 'm2', 'word6 '), says(5, 'm2', 'word7 '), says(6, 'm2', 'word8 ')], true);
        await tick(50);
        expect(words(sid)).toEqual([1, 2, 3, 1, 5, 6, 7, 8]);
      });
    });
    test('the feed connects again after it', async () => {
      const sid = await followed(6);
      await all(sid, count('m2', 7, 8));
      mockChat.load.mockResolvedValue(running(8));
      await again(sid, 6);
      await all(sid, count('m2', 7, 10), true);             // 9 and 10 were said while the feed was down
      await tick(50);
      expect(words(sid)).toEqual(upTo(10));
      await send(sid, says(6, 'm2', 'word11 '));
      expect(words(sid)).toEqual(upTo(11));
    });
    test('the record comes late and knows more than the feed gave: it goes on from the record', async () => {
      const { sid, give } = await open();
      await again(sid, 3);
      await all(sid, count('m2', 7, 8));                    // 4 to 6 reached the record, not this page
      await give(running(7));
      expect(words(sid)).toEqual(upTo(8));
      await send(sid, says(4, 'm2', 'word9 '));
      expect(words(sid)).toEqual(upTo(9));
    });
    test('a step that began before it gets its result, and one sent again is there once', async () => {
      const sid = await followed(2);
      const call = (n: number, id: string, oi: number) => [
        { type: 'response.output_item.added', sequence_number: n, output_index: oi, item: { type: 'function_call', id, name: 'bash', call_id: 'c1', arguments: '' } },
        { type: 'response.function_call_arguments.done', sequence_number: n + 1, output_index: oi, item_id: id, arguments: '{"x":1}' }];
      const result = (n: number, oi: number) => ({ type: 'response.output_item.added', sequence_number: n, output_index: oi, item: { type: 'function_call_output', id: `o${n}`, call_id: 'c1', output: 'ok' } });
      await all(sid, call(4, 'f1', 1));
      expect(steps(sid)).toHaveLength(1);
      await send(sid, result(0, 0));
      expect(steps(sid)).toHaveLength(1);
      expect(steps(sid)[0]).toMatchObject({ name: 'bash', result: 'ok' });
      await all(sid, [...call(0, 'f2', 0), result(2, 1), item(3, 'm3', 2), says(4, 'm3', 'word3 ', 2)]);
      expect(steps(sid)).toHaveLength(1);
      expect(words(sid)).toEqual(upTo(3));
    });
  });

  describe('once it has ended, a step among the words', () => {
    // the record keeps the steps apart from the text, so a turn drawn from it has them first
    const shape = (sid: string) => lastA(sid)?.blocks.map((b) => (b.kind === 'text' ? b.text.trim() : b.steps.map((x) => x.name).join()));
    const there = ['word1 word2', 'bash', 'word3'], first = ['bash', 'word1 word2 word3'];
    async function ran({ from = 0, last = { sequence_number: 7 } as object, recorded = said(1, 3), taken = false } = {}) {
      const { sid, give } = await open();
      await give(running(2));
      await send(sid, { type: 'harness.turn.started' }, true);
      const before = [{ type: 'response.created', sequence_number: 0 }, { type: 'response.in_progress', sequence_number: 1 }, word(1), word(2),
        { type: 'response.output_item.added', sequence_number: 4, output_index: 1, item: { type: 'function_call', name: 'bash', call_id: 'c1' } },
        { type: 'response.function_call_arguments.done', sequence_number: 5, output_index: 1, arguments: '{}' }];
      for (const e of before.slice(from)) await send(sid, e, true);
      await tick(50);
      await send(sid, { type: 'response.output_text.delta', sequence_number: taken ? 0 : 6, delta: 'word3 ' });
      mockChat.load.mockResolvedValue(record([turn({ assistant: recorded, tools: [{ name: 'bash', arguments: '{}' }], elapsed: 3, completed_at: 1793000000,
        files: [{ container_id: 'c', file_id: 'f1', filename: 'made.txt' }] })]));
      await send(sid, { type: 'response.completed', response: {}, ...last });
      await tick(2500);                                  // the settled read
      expect(lastA(sid)?.elapsed).toBe(3);
      expect(lastA(sid)?.files.map((f) => f.filename)).toEqual(['made.txt']);
      return sid;
    }

    test('stays where it was when the page followed the whole turn', async () => {
      expect(shape(await ran())).toEqual(there);
    });
    test('is the record’s when the start was missed', async () => {
      expect(shape(await ran({ from: 3 }))).toEqual(first);
    });
    test('is the record’s when the end has no number: something before it may be missing', async () => {
      expect(shape(await ran({ last: {} }))).toEqual(first);
    });
    test('is the record’s when the end’s number says that a piece before it is missing', async () => {
      expect(shape(await ran({ last: { sequence_number: 9 } }))).toEqual(first);
    });
    test('is the record’s when another server took the turn over', async () => {
      expect(shape(await ran({ taken: true, last: { sequence_number: 1 } }))).toEqual(first);
    });
    test('is the record’s when the record holds more', async () => {
      expect(shape(await ran({ recorded: said(1, 4) }))).toEqual(['bash', 'word1 word2 word3 word4']);
    });
  });

  test('the next turn is not mixed with the one before', async () => {
    const { sid, give } = await open();
    await give(running(2));
    await again(sid, 3);
    mockChat.load.mockResolvedValue(whole(3));
    await end(sid, 5);
    await tick(2500);
    await send(sid, { type: 'harness.turn.started', user_text: 'next' }, false, 'r2');
    await send(sid, { type: 'response.output_text.delta', sequence_number: 2, delta: 'Second' }, false, 'r2');
    expect(textOf(lastA(sid))).toBe('Second');
    expect(C.getConvState(sid).msgs.filter((m) => m.role === 'assistant')).toHaveLength(2);
  });
});

describe('Stop in a new task before it has its id', () => {
  const cancel = () => (require('@/lib/chat') as { cancelSession: jest.Mock }).cancelSession;
  /** a new task's first message, sent, and what its stream does next */
  function sending() {
    const on = {} as { h: StreamHandlers; end: (id: string | null) => void; fail: (e: Error) => void };
    mockChat.stream.mockImplementation((_o: StreamOpts, h: StreamHandlers) => { on.h = h; return new Promise((ok, no) => { on.end = ok; on.fail = no; }); });
    return on;
  }
  async function sent(sid: string | null = null) {
    const on = sending();
    cancel().mockReset().mockResolvedValue({ cancelled: true, status: 'cancelled' });
    await render(<Conv sid={sid} />);
    await act(async () => { void api.send('go'); });
    expect(api.busy).toBe(true);
    return on;
  }

  test('it reads as stopping, and the task is stopped once as its id comes', async () => {
    const on = await sent();
    await act(async () => { api.stop(); });
    expect(api.stopping).toBe(true);
    expect(cancel()).not.toHaveBeenCalled();
    await act(async () => { api.stop(); });
    let answer: (x: unknown) => void = () => {};
    cancel().mockImplementationOnce(() => new Promise((ok) => { answer = ok; }));
    await act(async () => { on.h.onSession!('s-late'); });
    expect(cancel().mock.calls).toEqual([['s-late']]);
    expect(api.stopping).toBe(true);
    await act(async () => { api.stop(); on.h.onSession!('s-late'); });
    expect(cancel()).toHaveBeenCalledTimes(1);
    await act(async () => { answer({ cancelled: true, status: 'cancelled' }); });
    expect([api.busy, api.stopping, (api.msgs[1] as AsstMsg).status]).toEqual([false, false, 'cancelled']);
  });
  test('two clicks in one moment are one', async () => {
    const on = await sent();
    await act(async () => { api.stop(); api.stop(); });
    await act(async () => { on.h.onSession!('s-two'); });
    expect(cancel().mock.calls).toEqual([['s-two']]);
  });
  test('without a click nothing is stopped', async () => {
    const on = await sent();
    await act(async () => { on.h.onSession!('s-none'); });
    expect([cancel().mock.calls.length, api.stopping, api.busy]).toEqual([0, false, true]);
  });
  test('the server could not stop it: Stop can be clicked again', async () => {
    const on = await sent();
    await act(async () => { api.stop(); });
    cancel().mockResolvedValueOnce({ cancelled: false, status: '' });
    await act(async () => { on.h.onSession!('s-again'); });
    expect([api.stopping, api.busy]).toEqual([false, true]);
    await act(async () => { api.stop(); });
    expect(cancel().mock.calls).toEqual([['s-again'], ['s-again']]);
  });
  test('the start fails: the click is over, and the next task is not stopped by it', async () => {
    const on = await sent();
    await act(async () => { api.stop(); });
    await act(async () => { on.fail(new Error('down')); });
    expect([api.stopping, api.busy]).toEqual([false, false]);
    await act(async () => { api.stop(); });                 // nothing runs: nothing to stop
    expect(api.stopping).toBe(false);
    await act(async () => { void api.send('go again'); });
    expect([api.stopping, api.busy]).toEqual([false, true]);
    await act(async () => { on.h.onSession!('s-next'); });
    expect(cancel()).not.toHaveBeenCalled();
  });
  test('the turn ends by itself first', async () => {
    const on = await sent();
    await act(async () => { api.stop(); });
    await act(async () => { on.h.onDone!('completed', {}); on.end('r1'); });
    expect([api.stopping, api.busy, (api.msgs[1] as AsstMsg).status]).toEqual([false, false, 'done']);
    expect(cancel()).not.toHaveBeenCalled();
  });
  test('another task is opened meanwhile: it is not stopped and does not read as stopping', async () => {
    const other = sidNew();
    C.setConvState(other, { msgs: [{ role: 'user', text: 'x' }, { role: 'assistant', blocks: [], files: [], status: 'running' }], busy: true, loaded: true });
    mockChat.load.mockResolvedValue(record([turn({ status: 'in_progress', assistant: '' })]));
    const on = await sent();
    await act(async () => { api.stop(); });
    await render(<Conv sid={other} />);
    expect([api.stopping, api.busy]).toEqual([false, true]);
    await act(async () => { on.h.onSession!('s-left'); });
    await tick();
    expect(cancel().mock.calls).toEqual([['s-left']]);       // the one it was clicked in, by its own id
    expect([api.stopping, api.busy, lastA(other)?.status]).toEqual([false, true, 'running']);
  });
});

describe('a send whose own stream ends before the turn does', () => {
  function streamThatStops(text: string) {
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => {
      h.onCreated?.('r2'); h.onSession?.(currentSid); h.onTextDelta?.(text);
      return 'r2';                                       // ended (dropped or silent past its deadline), no terminal event
    });
  }
  let currentSid = '';
  async function openIdle() {
    const sid = sidNew();
    currentSid = sid;
    mockChat.load.mockResolvedValue(record([turn()]));
    await render(<><Conv sid={sid} /><Bus harness="h1" /></>);
    mockChat.load.mockReset();
    return sid;
  }

  test('the record is read at once: a turn that ended settles from it', async () => {
    const sid = await openIdle();
    streamThatStops('Par');
    mockChat.load.mockResolvedValue(record([turn(), turn({ id: 'r2', user: 'next', assistant: 'Partial and then the rest' })]));
    await act(async () => { await api.send('next'); });
    await tick();
    expect(mockChat.load).toHaveBeenCalledTimes(1);
    expect(C.getConvState(sid).busy).toBe(false);
    expect(textOf(lastA(sid))).toBe('Partial and then the rest');
  });

  test('a record that has not caught up is read again at 1, 2 and 4 s, then left to the feeds', async () => {
    const sid = await openIdle();
    streamThatStops('Par');
    mockChat.load.mockResolvedValue(record([turn()]));           // the new turn has no record yet
    await act(async () => { await api.send('next'); });
    await tick();
    expect(mockChat.load).toHaveBeenCalledTimes(1);
    await tick(1000); expect(mockChat.load).toHaveBeenCalledTimes(2);
    await tick(1000); expect(mockChat.load).toHaveBeenCalledTimes(3);
    await tick(2000); expect(mockChat.load).toHaveBeenCalledTimes(4);
    await tick(60_000); expect(mockChat.load).toHaveBeenCalledTimes(4);
    expect(C.getConvState(sid).busy).toBe(true);
  });

  test('a failed read is the next one’s to try', async () => {
    const sid = await openIdle();
    streamThatStops('Par');
    mockChat.load.mockRejectedValueOnce(new Error('503'))
      .mockResolvedValue(record([turn(), turn({ id: 'r2', user: 'next', assistant: 'Done' })]));
    await act(async () => { await api.send('next'); });
    await tick();
    expect(C.getConvState(sid).busy).toBe(true);
    await tick(1000);
    expect(C.getConvState(sid).busy).toBe(false);
    expect(textOf(lastA(sid))).toBe('Done');
  });

  test('the feed draws the rest and ends it; the answer then is the record’s whole one, not the gap', async () => {
    const sid = await openIdle();
    streamThatStops('Par');
    mockChat.load.mockResolvedValue(record([turn(), turn({ id: 'r2', user: 'next', status: 'running', assistant: '' })]));
    await act(async () => { await api.send('next'); });
    await tick(8000);                                  // read now and at 1, 2, 4 s: still running
    // what was said while the stream was silent never reached this tab; the feed draws from here on
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r2', event: { type: 'response.output_text.delta', delta: ' the end' } }); });
    expect(textOf(lastA(sid))).toBe('Par the end');
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r2', event: { type: 'response.completed', response: {} } }); });
    expect(C.getConvState(sid).busy).toBe(false);
    mockChat.load.mockResolvedValue(record([turn(), turn({ id: 'r2', user: 'next', assistant: 'Partial, the middle, the end', elapsed: 12 })]));
    await tick(2500);                                  // the settled read
    expect(textOf(lastA(sid))).toBe('Partial, the middle, the end');
    expect(lastA(sid)?.elapsed).toBe(12);
  });

  // What a gateway that keeps no elapsed answers while a turn is written (#451): the session already
  // says the turn ended, so the record reads as ended, but it is still the running one (completed_at
  // null) and its produced files are not in it yet. The turn's last write says when it ended and
  // holds the files.
  const report = { container_id: 'c1', file_id: 'f1', filename: 'report.csv' };
  test('a produced file the record holds only once the turn is written whole shows without a reload', async () => {
    const sid = await openIdle();
    streamThatStops('Done');
    const midWrite = turn({ id: 'r2', user: 'next', assistant: 'Done', completed_at: null, files: [] });
    mockChat.load.mockResolvedValue(record([turn({ completed_at: 1 }), midWrite]));
    await act(async () => { await api.send('next'); });
    await tick();
    expect(C.getConvState(sid).busy).toBe(false);      // settled from the record read mid-write
    await tick(2500);                                  // the settled read: still mid-write
    expect(lastA(sid)?.files).toEqual([]);
    mockChat.load.mockResolvedValue(record([turn({ completed_at: 1 }), { ...midWrite, completed_at: 1793000000, files: [report] }]));
    await tick(6000);                                  // the next read finds the turn's last write
    expect(lastA(sid)?.files).toEqual([report]);
    expect(lastA(sid)?.elapsed).toBeUndefined();
    expect(textOf(lastA(sid))).toBe('Done');
  });

  test('a record that does not hold this turn yet gives it nothing of the turn before', async () => {
    const sid = await openIdle();
    streamThatStops('Done');
    mockChat.load.mockResolvedValue(record([turn({ completed_at: 1, files: [report] })]));
    await act(async () => { await api.send('next'); });
    await tick();
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r2', event: { type: 'response.completed', response: {} } }); });
    expect(C.getConvState(sid).busy).toBe(false);
    await tick(2500);                                  // the settled read: the record ends on the previous turn
    expect(lastA(sid)?.files).toEqual([]);
    mockChat.load.mockResolvedValue(record([turn({ completed_at: 1, files: [report] }),
      turn({ id: 'r2', user: 'next', assistant: 'Done', completed_at: 1793000000, files: [] })]));
    await tick(6000);
    expect(lastA(sid)?.files).toEqual([]);
  });
});

describe('an answer this tab streamed itself, once it has ended', () => {
  test('each step stays where it was taken, also when the record holds more', async () => {
    const sid = sidNew();
    mockChat.load.mockResolvedValue(record([]));
    await render(<Conv sid={sid} />);
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => {
      h.onSession?.(sid); h.onTextDelta?.('First'); h.onToolCall?.('bash', '{}', 'c1'); h.onTextDelta?.('Second'); h.onDone?.('completed', {});
      return 'r1';
    });
    mockChat.load.mockResolvedValue(record([turn({ user: 'go', assistant: 'First Second and more', tools: [{ name: 'bash', arguments: '{}' }], elapsed: 4 })]));
    await act(async () => { await api.send('go'); });
    await tick(2500);                                    // the settled read
    expect(lastA(sid)?.elapsed).toBe(4);
    expect(lastA(sid)?.blocks.map((b) => (b.kind === 'text' ? b.text : b.steps.map((y) => y.name).join()))).toEqual(['First', 'bash', 'Second']);
  });
});

describe('one live feed per harness in a tab', () => {
  test('two surfaces listening share one connection; each delta lands once; both hear the edges', async () => {
    const sid = sidNew();
    C.setConvState(sid, { msgs: [{ role: 'user', text: 'go' }, { role: 'assistant', blocks: [], files: [], status: 'running' }], busy: true, loaded: true });
    const a = jest.fn(), b = jest.fn();
    await render(<><Bus harness="h9" onActivity={a} /><Bus harness="h9" onActivity={b} /></>);
    expect(mockChat.bus.filter((x) => x.harness === 'h9')).toHaveLength(1);
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r1', event: { type: 'response.output_text.delta', delta: 'once' } }); });
    expect(textOf(lastA(sid))).toBe('once');
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r1', event: { type: 'response.completed', response: {} } }); });
    expect(a).toHaveBeenCalledTimes(1);
    expect(b).toHaveBeenCalledTimes(1);
    await render(<Bus harness="h9" onActivity={a} />);
    expect(mockChat.bus[0].stop).not.toHaveBeenCalled();
    await render(null);
    expect(mockChat.bus[0].stop).toHaveBeenCalledTimes(1);
  });

  test('a settled answer takes no more text from the feed (it can run behind the record)', async () => {
    const sid = sidNew();
    C.setConvState(sid, { msgs: [{ role: 'user', text: 'go' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Whole answer' }], files: [], status: 'done' }], busy: false, loaded: true });
    await render(<Bus harness="h8" />);
    await act(async () => { mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r1', event: { type: 'response.output_text.delta', delta: 'answer' } }); });
    expect(textOf(lastA(sid))).toBe('Whole answer');
  });
});

describe('a message sent while its task is still working', () => {
  const back = jest.fn();
  function ConvR({ sid }: { sid: string }) {
    api = C.useConversationTurn({ harnessId: 'h1', sessionId: sid, target: { name: 'Helper', backend: 'claude' }, onRan: () => {}, onRefused: back });
    return null;
  }
  const busy = Object.assign(new Error('This task is still working. Send your message when it has finished.'), { status: 409, code: 'session_busy' });
  beforeEach(() => { back.mockReset(); });

  test('goes back to the composer with its file and the reason, and the thread is as it was; it can be sent again', async () => {
    mockChat.load.mockResolvedValue(record([turn()]));
    await render(<ConvR sid={sidNew()} />);
    mockChat.stream.mockRejectedValueOnce(busy);
    let took: boolean | undefined;
    await act(async () => { took = await api.send('And then?', [{ name: 'a.txt', dataUri: 'data:text/plain;base64,YQ==' }]); });
    await tick();
    expect(took).toBe(false);
    expect(back.mock.calls).toEqual([['And then?', [{ name: 'a.txt', dataUri: 'data:text/plain;base64,YQ==' }], busy.message]]);
    expect(api.msgs).toHaveLength(2);
    expect(textOf(api.msgs[1])).toBe('Hello there');
    expect(api.busy).toBe(false);
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r2'); h.onDone?.('completed', {}); return 'r2'; });
    await act(async () => { await api.send('And then?'); });
    await tick();
    expect(mockChat.stream.mock.calls[1][0]).toMatchObject({ input: 'And then?', previousResponseId: 'r1' });
    expect(api.msgs).toHaveLength(4);
  });

  test('any other refusal of a follow-up stays in the thread with what happened', async () => {
    mockChat.load.mockResolvedValue(record([turn()]));
    await render(<ConvR sid={sidNew()} />);
    mockChat.stream.mockRejectedValueOnce(Object.assign(new Error('Too long.'), { status: 413, code: 'input_too_long' }));
    await act(async () => { await api.send('And then?'); });
    await tick();
    expect(back).not.toHaveBeenCalled();
    expect(api.msgs).toHaveLength(4);
    expect(textOf(api.msgs[3])).toContain('Error: Too long.');
  });
});

describe('a question the turn ends on', () => {
  const Q = { type: 'input_request', id: 'inreq_1', kind: 'free_text', prompt: 'Which day?' };
  const ended = { output: [{ type: 'message' }, Q], incomplete_details: { reason: 'input_required' } };
  function ConvA({ sid = null }: { sid?: string | null }) {
    api = C.useConversationTurn({ harnessId: 'h1', sessionId: sid, target: { name: 'Helper', backend: 'claude' }, onRan: () => {} });
    return null;
  }

  test('a turn that ends on a question carries it', async () => {
    const sid = sidNew();
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r1'); h.onSession?.(sid); h.onDone?.('incomplete', ended); return 'r1'; });
    mockChat.load.mockResolvedValue({ turns: [], lastResponseId: null });
    await render(<ConvA sid={sid} />);
    await act(async () => { await api.send('Plan it'); });
    await tick();
    const last = C.getConvState(sid).msgs[1] as Conversation.AsstMsg;
    expect([last.status, last.incompleteReason, last.inputRequest?.id]).toEqual(['incomplete', 'input_required', 'inreq_1']);
  });
  test('a task opened again has its waiting question, and the answer goes on from the turn that asked', async () => {
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r2'); h.onDone?.('completed', {}); return 'r2'; });
    mockChat.load.mockResolvedValue(record([turn({ id: 'r1', status: 'incomplete', incomplete_reason: 'input_required', input_request: Q } as never)]));
    await render(<ConvA sid={sidNew()} />);
    expect((api.msgs[1] as Conversation.AsstMsg).inputRequest?.id).toBe('inreq_1');
    const input = [{ type: 'input_response', input_request_id: 'inreq_1', answer: 'Monday' }];
    await act(async () => { await api.send('Monday', [], { input }); });
    expect(mockChat.stream.mock.calls[0][0]).toMatchObject({ input, previousResponseId: 'r1' });
  });
  test.each([[409, 'input_request_closed', 'gone'], [410, 'input_request_expired', 'expired']])(
    'an answer refused with %i leaves the thread, and its question says it is closed', async (status, code, closed) => {
      mockChat.stream.mockRejectedValue(Object.assign(new Error('refused'), { status, code }));
      mockChat.load.mockResolvedValue(record([turn({ id: 'r1', status: 'incomplete', incomplete_reason: 'input_required', input_request: Q } as never)]));
      await render(<ConvA sid={sidNew()} />);
      await act(async () => { await api.send('Monday', [], { input: [{ type: 'input_response', input_request_id: 'inreq_1', answer: 'Monday' }] }); });
      await tick();
      expect(api.msgs).toHaveLength(2);
      expect((api.msgs[1] as Conversation.AsstMsg).inputRequest).toMatchObject({ id: 'inreq_1', closed });
      expect(api.busy).toBe(false);
    });
  const asking = () => record([turn({ id: 'r1', status: 'incomplete', incomplete_reason: 'input_required', input_request: Q } as never)]);
  const monday = { input: [{ type: 'input_response', input_request_id: 'inreq_1', answer: 'Monday' }] };
  const answer = async () => { await act(async () => { await api.send('Monday', [], monday); }); await tick(); };
  test.each([
    ['offline', new TypeError('Failed to fetch'), 'Not sent. Check your connection and try again.'],
    ['a 503 with no words of its own', Object.assign(new Error('responses failed: 503 <html>'), { status: 503, code: '' }), 'Your answer could not be sent. Try again.'],
    ['a 503', Object.assign(new Error('Try again in a moment.'), { status: 503, code: 'server_error' }), 'Try again in a moment.'],
    ['a busy task', Object.assign(new Error('This task is still working.'), { status: 409, code: 'session_busy' }), 'This task is still working.'],
  ])('%s: the question still waits, with why its answer did not go, and the same answer goes again', async (_n, err, message) => {
    mockChat.stream.mockRejectedValueOnce(err);
    mockChat.load.mockResolvedValue(asking());
    await render(<ConvA sid={sidNew()} />);
    await answer();
    expect(api.msgs).toHaveLength(2);
    expect((api.msgs[1] as Conversation.AsstMsg).inputRequest).toEqual(Q);
    expect(api.answerFailed).toEqual({ id: 'inreq_1', message, param: '' });
    expect(api.busy).toBe(false);
    mockChat.stream.mockImplementation(async (_o: StreamOpts, h: StreamHandlers) => { h.onCreated?.('r2'); h.onDone?.('completed', {}); return 'r2'; });
    await answer();
    expect(mockChat.stream.mock.calls[1][0]).toMatchObject({ ...monday, previousResponseId: 'r1' });
    expect(api.answerFailed).toBeNull();
    expect(api.msgs).toHaveLength(4);
  });
  test('an answer the question does not take says which part of it', async () => {
    mockChat.stream.mockRejectedValueOnce(Object.assign(new Error('At most 9.'), { status: 422, code: 'input_response_invalid', param: 'answers.q2' }));
    mockChat.load.mockResolvedValue(asking());
    await render(<ConvA sid={sidNew()} />);
    await answer();
    expect(api.answerFailed).toEqual({ id: 'inreq_1', message: 'At most 9.', param: 'answers.q2' });
  });
  test('an answer that arrived though its reply was lost: sent again it is refused, and the question reads closed', async () => {
    mockChat.stream.mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(Object.assign(new Error('x'), { status: 409, code: 'input_request_closed' }));
    mockChat.load.mockResolvedValue(asking());
    const sid = sidNew();
    await render(<><ConvA sid={sid} /><Bus harness="h1" /></>);
    await answer();
    // the turn that answer started goes on: its events are not the asking turn's
    const feed = (event: Record<string, unknown>) => mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r2', event } as unknown as BusMsg);
    await act(async () => {
      feed({ type: 'response.output_text.annotation.added', annotation: { type: 'container_file_citation', container_id: 'c', file_id: 'f', filename: 'plan.md' } });
      feed({ type: 'response.completed', response: {} });
    });
    expect(api.msgs[1]).toMatchObject({ status: 'incomplete', files: [], inputRequest: Q });
    await answer();
    expect(mockChat.stream.mock.calls.map((c) => c[0].previousResponseId)).toEqual(['r1', 'r1']);
    expect(mockChat.stream.mock.calls.map((c) => c[0].input)).toEqual([monday.input, monday.input]);
    expect(api.msgs).toHaveLength(2);
    expect((api.msgs[1] as Conversation.AsstMsg).inputRequest).toMatchObject({ id: 'inreq_1', closed: 'gone' });
    expect(api.answerFailed).toBeNull();
  });
  test('sent again while the turn the lost answer started is still running: no longer open, and that turn is the only one', async () => {
    mockChat.stream.mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(Object.assign(new Error('That input request was already answered.'), { status: 409, code: 'input_not_pending' }));
    mockChat.load.mockResolvedValue(asking());
    const sid = sidNew();
    await render(<><ConvA sid={sid} /><Bus harness="h1" /></>);
    await answer();
    expect(api.answerFailed).toMatchObject({ id: 'inreq_1' });
    // the turn it started is in the middle of its work: nothing of it says the question is answered
    await act(async () => {
      mockChat.bus[0].onMsg({ session_id: sid, response_id: 'r2', event: { type: 'response.output_text.delta', delta: 'Working on it' } } as unknown as BusMsg);
    });
    expect((api.msgs[1] as Conversation.AsstMsg).inputRequest).toEqual(Q);
    await answer();
    expect((api.msgs[1] as Conversation.AsstMsg).inputRequest).toMatchObject({ id: 'inreq_1', closed: 'gone' });
    expect(api.answerFailed).toBeNull();
    expect(api.busy).toBe(false);
    // two sends of one answer to one question, and no third by itself; no second question or answer on the page
    expect(mockChat.stream.mock.calls.map((c) => [c[0].previousResponseId, c[0].input])).toEqual([['r1', monday.input], ['r1', monday.input]]);
    expect(api.msgs).toHaveLength(2);
  });
  test('a busy task, or a refusal of a plain message, closes no question', () => {
    const answer = [{ type: 'input_response' }];
    expect(C.answerRefusal(answer, 409, 'session_busy')).toBeUndefined();
    expect(C.answerRefusal(answer, 400, '')).toBeUndefined();
    expect(C.answerRefusal(undefined, 409, '')).toBeUndefined();
  });
  test('a form keeps every field the turns list gives it', () => {
    const f = { id: 'inreq_f', type: 'input_request', status: 'completed', kind: 'form', prompt: 'Details', title: 'Trip', expires_at: 1900000000, questions: [
      { id: 'q1', kind: 'choice', prompt: 'Where?', header: 'Where', options: [{ id: 'a', label: 'Lisbon', description: 'Mild' }], multiple: true, allow_other: true },
      { id: 'q2', kind: 'number', prompt: 'How many?', min: 1, max: 9, step: 1 }] };
    const { msgs } = C.msgsFromTurns([turn({ status: 'incomplete', incomplete_reason: 'input_required', input_request: f } as never)]);
    expect((msgs[1] as Conversation.AsstMsg).inputRequest).toEqual(f);
  });
  test('a task opened again after its question was answered has none waiting', async () => {
    mockChat.load.mockResolvedValue(record([turn({ id: 'r1', status: 'incomplete', incomplete_reason: 'input_required' } as never), turn({ id: 'r2' })]));
    await render(<ConvA sid={sidNew()} />);
    expect(api.msgs.some((m) => m.role === 'assistant' && !!m.inputRequest)).toBe(false);
  });
  test('read from the record, the turn has its question', () => {
    const { msgs } = C.msgsFromTurns([turn({ status: 'incomplete', incomplete_reason: 'input_required', input_request: Q } as never)]);
    expect((msgs[1] as Conversation.AsstMsg).inputRequest?.id).toBe('inreq_1');
  });
});
