/** @jest-environment jsdom */
// A voice call's turns are its task's conversation (Richard 11-30): the task's live events fold into the same
// messages a text task's stream does (the caller's words as their message, each answer as the agent's turn, its tool
// calls with their results as steps, its reasoning as thinking), and once the call is over the task is read again
// from its record, which wins.
import type { SessionTurn } from './chat';

const mockLoad = jest.fn();
jest.mock('@/lib/chat', () => ({
  loadSessionTurns: (...a: unknown[]) => mockLoad(...a),
  streamResponse: jest.fn(),
  cancelSession: jest.fn(),
  subscribeHarnessEvents: () => () => {},
}));
jest.mock('@/lib/workspace-feed', () => ({ subscribeWorkspaceFeed: () => () => {} }));
jest.mock('@/lib/analytics', () => ({ track: jest.fn() }));
jest.mock('@/lib/harness', () => ({ oobById: () => null }));
jest.mock('@/lib/workspace', () => ({ getCurrentWorkspaceRef: () => null }));
jest.mock('@/lib/feed-turns', () => ({ emitFeedTurn: jest.fn() }));

import { _busSuppress, callFeed, feedTurnOf, getConvState, placeUtterance, readCallRecord, setConvState, type AsstMsg, type Msg } from './conversation';

const said = (msgs: Msg[]) => msgs.map((m) => (m.role === 'user' ? `you: ${m.text}`
  : `agent(${m.status}): ${(m as AsstMsg).blocks.map((b) => (b.kind === 'text' ? b.text
    : `[${b.reasoning ? `thinking: ${b.reasoning}; ` : ''}${b.steps.map((s) => `${s.name}(${s.args}) -> ${s.result ?? '…'}`).join(', ')}]`)).join(' ')}`));

const answer = (rid: string, text: string) => [
  { type: 'response.created', response: { id: rid, status: 'in_progress' } },
  { type: 'response.output_item.added', output_index: 0, item: { type: 'message', id: `m_${rid}`, role: 'assistant', content: [] } },
  ...text.split(/(?<= )/).map((delta) => ({ type: 'response.output_text.delta', output_index: 0, delta })),
  { type: 'response.output_item.done', output_index: 0, item: { type: 'message', id: `m_${rid}`, role: 'assistant', content: [{ type: 'output_text', text }] } },
  { type: 'response.completed', response: { id: rid, status: 'completed' } },
];

let n = 0;
const fresh = () => `sess_call_${++n}`;

test('the caller’s words and each spoken answer are drawn as a text task’s turns, as they are said', () => {
  const sid = fresh();
  const f = callFeed(sid);
  expect(_busSuppress.has(sid)).toBe(true);           // the setup's own feed leaves this task to the call
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: ' What is on today? ' });
  const [created, ...rest] = answer('r1', 'Two meetings.');
  f.fold(created);
  expect(said(getConvState(sid).msgs)).toEqual(['you: What is on today?', 'agent(running): ']);
  for (const e of rest.slice(0, 2)) f.fold(e);
  expect(said(getConvState(sid).msgs)).toEqual(['you: What is on today?', 'agent(running): Two ']);
  for (const e of rest.slice(2)) f.fold(e);
  expect(said(getConvState(sid).msgs)).toEqual(['you: What is on today?', 'agent(done): Two meetings.']);
  // the answer has the clock a text turn has: when it began and ended
  const a = getConvState(sid).msgs[1] as AsstMsg;
  expect(a.clock?.id).toBe('r1');
  // the same words twice are drawn once; nothing said is not a message
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'What is on today?' });
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u2', transcript: '   ' });
  expect(getConvState(sid).msgs).toHaveLength(2);
  f.end();
  expect(_busSuppress.has(sid)).toBe(false);
});

// a turn as the call's events carry it: each event names its turn (response_id), as the record does
const turnEvents = (rid: string, items: Record<string, unknown>[]) => [
  { type: 'response.created', response_id: rid, response: { id: rid, status: 'in_progress', output: [], metadata: { realtime: true } } },
  { type: 'response.in_progress', response_id: rid, response: { id: rid, status: 'in_progress', output: [] } },
  ...items.map((e) => ({ ...e, response_id: rid })),
];
const said_ = (text: string) => [
  { type: 'response.output_item.added', output_index: 0, item: { type: 'message', id: 'msg', role: 'assistant', content: [] } },
  { type: 'response.content_part.added', item_id: 'msg', output_index: 0, content_index: 0, part: { type: 'output_text', text: '' } },
  { type: 'response.output_text.delta', item_id: 'msg', output_index: 0, content_index: 0, delta: text },
  { type: 'response.output_text.done', item_id: 'msg', output_index: 0, content_index: 0, text },
  { type: 'response.content_part.done', item_id: 'msg', output_index: 0, content_index: 0, part: { type: 'output_text', text } },
  { type: 'response.output_item.done', output_index: 0, item: { type: 'message', id: 'msg', role: 'assistant', content: [{ type: 'output_text', text }] } },
];

test('a tool call and its result are a step of the turn that called it; the words after it are the next turn, as the record keeps them', () => {
  const sid = fresh();
  const f = callFeed(sid);
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'Weather in Paris?', response_id: null });
  for (const e of [
    ...turnEvents('resp_1', [
      { type: 'response.output_item.added', output_index: 0, item: { type: 'function_call', name: 'weather__lookup', call_id: 'c1', arguments: '' } },
      { type: 'response.function_call_arguments.delta', output_index: 0, item_id: 'fc1', delta: '{"city":' },
      { type: 'response.function_call_arguments.done', output_index: 0, item_id: 'fc1', arguments: '{"city":"Paris"}' },
      { type: 'response.output_item.done', output_index: 0, item: { type: 'function_call', name: 'weather__lookup', call_id: 'c1', arguments: '{"city":"Paris"}' } },
      { type: 'response.output_item.added', output_index: 1, item: { type: 'function_call_output', call_id: 'c1', output: '18 C, sunny' } },
      { type: 'response.completed', response: { id: 'resp_1', status: 'completed' } },
    ]),
    ...turnEvents('resp_2', [...said_('It is 18 degrees and sunny.'), { type: 'response.completed', response: { id: 'resp_2', status: 'completed' } }]),
  ]) f.fold(e);
  expect(said(getConvState(sid).msgs)).toEqual([
    'you: Weather in Paris?',
    'agent(done): [weather__lookup({"city":"Paris"}) -> 18 C, sunny]',
    'agent(done): It is 18 degrees and sunny.',
  ]);
  // each answer is its turn: the same id the record gives it
  expect((getConvState(sid).msgs as AsstMsg[]).filter((m) => m.role === 'assistant').map((m) => m.clock?.id)).toEqual(['resp_1', 'resp_2']);
  f.end();
});

test('words transcribed after their turn began go before its answer; words waiting for the next turn go at the end', () => {
  const sid = fresh();
  const f = callFeed(sid);
  for (const e of turnEvents('resp_0', [...said_('Hello, how can I help?'), { type: 'response.completed', response: { id: 'resp_0' } }])) f.fold(e);
  for (const e of turnEvents('resp_1', [{ type: 'response.output_text.delta', output_index: 0, delta: 'Two meetings.' }])) f.fold(e);
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'What is on today?', response_id: 'resp_1' });
  expect(said(getConvState(sid).msgs)).toEqual(['agent(done): Hello, how can I help?', 'you: What is on today?', 'agent(running): Two meetings.']);
  // words said over it, waiting for the next turn: shown at once, and the next turn's answer follows them
  f.fold({ type: 'realtime.speech_started', response_id: null });
  f.fold({ type: 'response.failed', response_id: 'resp_1', response: { id: 'resp_1', status: 'cancelled' } });
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u2', transcript: 'Wait, and tomorrow?', response_id: null });
  for (const e of turnEvents('resp_2', said_('One meeting.'))) f.fold(e);
  expect(said(getConvState(sid).msgs)).toEqual([
    'agent(done): Hello, how can I help?', 'you: What is on today?', 'agent(cancelled): Two meetings.',
    'you: Wait, and tomorrow?', 'agent(running): One meeting.',
  ]);
  // a turn's events go to that turn's answer only: a late one for a closed turn changes nothing
  f.fold({ type: 'response.output_text.delta', response_id: 'resp_1', output_index: 0, delta: ' More.' });
  expect(said(getConvState(sid).msgs)[2]).toBe('agent(cancelled): Two meetings.');
  expect(placeUtterance([], 'Hi')).toEqual([{ role: 'user', text: 'Hi' }]);
  f.end();
});

test('a turn already drawn is drawn once (the same response id)', () => {
  const sid = fresh();
  const f = callFeed(sid);
  const evs = turnEvents('resp_1', [...said_('Hi.')]);
  for (const e of evs) f.fold(e);
  f.fold(evs[0]);
  f.fold(evs[1]);
  expect(said(getConvState(sid).msgs)).toEqual(['agent(running): Hi.']);
  f.end();
});

test('a failed answer says so in its turn, and the call’s end closes an answer left half said', () => {
  const sid = fresh();
  const f = callFeed(sid);
  f.fold({ type: 'response.created', response: { id: 'r1' } });
  f.fold({ type: 'error', message: 'The model stopped.' });
  f.fold({ type: 'response.failed', response: { id: 'r1', status: 'failed' } });
  f.fold({ type: 'response.created', response: { id: 'r2' } });
  f.fold({ type: 'response.output_text.delta', delta: 'And then' });
  f.end();
  const ms = getConvState(sid).msgs as AsstMsg[];
  expect(ms.map((m) => m.status)).toEqual(['failed', 'done']);
  expect(said(ms)[1]).toBe('agent(done): And then');
  // nothing folds once it is over
  f.fold({ type: 'response.output_text.delta', delta: ' more' });
  expect(said(getConvState(sid).msgs)[1]).toBe('agent(done): And then');
});

const turn = (o: Partial<SessionTurn>): SessionTurn => ({ id: 'resp_x', status: 'completed', user: '', assistant: '', tools: [], files: [], ...o });

test('once over, the task is read from its record, read again while the record is behind what was drawn', async () => {
  jest.useFakeTimers();
  const sid = fresh();
  const f = callFeed(sid);
  f.fold({ type: 'realtime.input_transcript.done', transcript: 'What is on today?' });
  for (const e of answer('r1', 'Two meetings.')) f.fold(e);
  f.end();
  const clock = (getConvState(sid).msgs[1] as AsstMsg).clock;
  mockLoad.mockReset();
  mockLoad.mockResolvedValueOnce({ turns: [], lastResponseId: null });
  mockLoad.mockResolvedValueOnce({ turns: [turn({ id: 'resp_1', user: 'What is on today?', assistant: 'You have two meetings.' })], lastResponseId: 'resp_1' });
  const p = readCallRecord(sid, [0, 1500]);
  await jest.advanceTimersByTimeAsync(0);
  expect(said(getConvState(sid).msgs)).toEqual(['you: What is on today?', 'agent(done): Two meetings.']);   // the record was behind
  await jest.advanceTimersByTimeAsync(1500);
  const turns = await p;
  expect(turns?.map((t) => t.id)).toEqual(['resp_1']);
  expect(said(getConvState(sid).msgs)).toEqual(['you: What is on today?', 'agent(done): You have two meetings.']);
  expect((getConvState(sid).msgs[1] as AsstMsg).clock).toBe(clock);                                    // one for one: its clock is kept
  expect(getConvState(sid).prevId).toBe('resp_1');
  jest.useRealTimers();
});

test('a record that never catches up leaves the live drawing; one that cannot be read is tried again; a task gone stops it', async () => {
  const sid = fresh();
  setConvState(sid, { msgs: [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [{ kind: 'text', text: 'Hello.' }], files: [], status: 'done' }] });
  mockLoad.mockReset();
  mockLoad.mockRejectedValueOnce(new Error('503'));
  mockLoad.mockResolvedValueOnce({ turns: [], lastResponseId: null });
  await readCallRecord(sid, [0, 0]);
  expect(mockLoad).toHaveBeenCalledTimes(2);
  expect(said(getConvState(sid).msgs)).toEqual(['you: Hi', 'agent(done): Hello.']);
  mockLoad.mockReset();
  mockLoad.mockResolvedValueOnce({ turns: [], lastResponseId: null, missing: true });
  await expect(readCallRecord(sid, [0, 0])).resolves.toBeNull();
  expect(mockLoad).toHaveBeenCalledTimes(1);
  // a record that splits an exchange's answer differently is still the record: drawn, without the live clocks
  mockLoad.mockReset();
  mockLoad.mockResolvedValueOnce({ turns: [turn({ user: 'Hi', assistant: 'Hello.' }), turn({ assistant: 'Anything else?' })], lastResponseId: 'r' });
  await readCallRecord(sid, [0]);
  expect(said(getConvState(sid).msgs)).toEqual(['you: Hi', 'agent(done): Hello.', 'agent(done): Anything else?']);
  expect((getConvState(sid).msgs as AsstMsg[]).filter((m) => m.role === 'assistant').every((m) => !m.clock)).toBe(true);
  // and one that holds fewer exchanges than were said is behind
  setConvState(sid, { msgs: [{ role: 'user', text: 'Hi' }, { role: 'user', text: 'Again' }] });
  mockLoad.mockReset();
  mockLoad.mockResolvedValueOnce({ turns: [turn({ user: 'Hi', assistant: 'Hello.' })], lastResponseId: 'r' });
  await readCallRecord(sid, [0]);
  expect(said(getConvState(sid).msgs)).toEqual(['you: Hi', 'you: Again']);
});

test('the caller’s words are drawn as they are said, then whole where the record keeps them', () => {
  const sid = fresh();
  const f = callFeed(sid);
  for (const e of turnEvents('resp_0', [...said_('Hello, how can I help?'), { type: 'response.completed', response: { id: 'resp_0' } }])) f.fold(e);
  // while the caller speaks: one line at the end, growing with each piece
  f.fold({ type: 'realtime.input_transcript.delta', item_id: 'u1', delta: ' Hello,' });
  expect(said(getConvState(sid).msgs)).toEqual(['agent(done): Hello, how can I help?', 'you: Hello,']);
  f.fold({ type: 'realtime.input_transcript.delta', item_id: 'u1', delta: ' build a' });
  f.fold({ type: 'realtime.input_transcript.delta', item_id: 'u1', delta: ' hello world.py file.' });
  expect(said(getConvState(sid).msgs)).toEqual(['agent(done): Hello, how can I help?', 'you: Hello, build a hello world.py file.']);
  // the answer begins before the words are final, and the final words name it: they go before its answer, once
  for (const e of turnEvents('resp_1', [{ type: 'response.output_text.delta', output_index: 0, delta: 'Building it.' }])) f.fold(e);
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'Hello, build a hello world.py file.', response_id: 'resp_1' });
  expect(said(getConvState(sid).msgs)).toEqual([
    'agent(done): Hello, how can I help?', 'you: Hello, build a hello world.py file.', 'agent(running): Building it.',
  ]);
  // a late piece of words already final changes nothing; nor does the same final words again
  f.fold({ type: 'realtime.input_transcript.delta', item_id: 'u1', delta: ' More.' });
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'Hello, build a hello world.py file.' });
  expect(said(getConvState(sid).msgs).filter((x) => x.startsWith('you:'))).toEqual(['you: Hello, build a hello world.py file.']);
  // words that turn out empty take their line away
  f.fold({ type: 'realtime.input_transcript.delta', item_id: 'u2', delta: 'Um' });
  f.fold({ type: 'realtime.input_transcript.done', item_id: 'u2', transcript: '  ' });
  expect(said(getConvState(sid).msgs).filter((x) => x.startsWith('you:'))).toEqual(['you: Hello, build a hello world.py file.']);
});

test('the task runs while the call does, and is over the moment the call is', () => {
  const sid = fresh();
  const f = callFeed(sid);
  expect(feedTurnOf(sid)?.on).toBe(true);
  f.end();
  expect(feedTurnOf(sid)?.on).toBe(false);
});
