// What the call sheet shows, from the call's events: where the call stands, what was said in what order, which
// tools ran, and why it ended, in the caller's words.
import {
  callReducer, clock, endWords, endingOf, initialCall, micError, placeError, stateWords, toolWords,
  type CallAction, type CallState, type ServerEvent,
} from './callState';

const ev = (event: ServerEvent, at = 1000): CallAction => ({ type: 'event', event, at });
const run = (actions: CallAction[], from: CallState = initialCall()) => actions.reduce(callReducer, from);
const live = (at = 1000) => run([{ type: 'local.placing' }, { type: 'local.placed', maxMinutes: 10 }, ev({ type: 'realtime.session.live' }, at)]);
const said = (s: CallState) => s.lines.map((l) => (l.kind === 'tool' ? `[${l.name}${l.done ? '' : '…'}]` : `${l.kind}: ${l.text}`));

test('the microphone, calling, connecting, then live when the call says so', () => {
  let s = initialCall();
  expect(s.phase).toBe('mic');
  expect(stateWords(s, 0)).toBe('Allow your microphone to start the call');
  s = callReducer(s, { type: 'local.placing' });
  expect(stateWords(s, 0)).toBe('Calling…');
  s = callReducer(s, { type: 'local.placed', maxMinutes: 10 });
  expect([s.phase, s.maxMinutes, stateWords(s, 0)]).toEqual(['connecting', 10, 'Connecting…']);
  s = callReducer(s, ev({ type: 'realtime.session.live' }, 5000));
  expect([s.phase, s.liveAt]).toEqual(['live', 5000]);
  expect(stateWords(s, 5000 + 83_000)).toBe('Live · 1:23');
  s = callReducer(s, { type: 'local.muted', muted: true });
  expect(stateWords(s, 5000 + 83_000)).toBe('Live · 1:23 · Muted');
});

test('the harness speaking is live too, should its live event not have come first; the first time counts', () => {
  const s = run([{ type: 'local.placed', maxMinutes: 10 },
    ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'Hi' }, 7000)]);
  expect([s.phase, s.liveAt]).toEqual(['live', 7000]);
  expect(callReducer(s, ev({ type: 'realtime.session.live' }, 9000)).liveAt).toBe(7000);
  expect(callReducer(callReducer(initialCall(), { type: 'local.placed', maxMinutes: 10 }), { type: 'local.heard', at: 3 }).phase).toBe('live');
});

test('the harness’s words build up from their deltas, and the done event’s text is the one kept', () => {
  let s = live();
  s = callReducer(s, ev({ type: 'response.created', response: { id: 'r1', input: [] } }));
  s = callReducer(s, ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'It is ' }));
  s = callReducer(s, ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'sunny' }));
  expect(said(s)).toEqual(['them: It is sunny']);
  expect(s.lines[0]).toMatchObject({ done: false });
  s = callReducer(s, ev({ type: 'realtime.output_transcript.done', response_id: 'r1', item_id: 'm1', transcript: 'It is sunny.' }));
  expect(said(s)).toEqual(['them: It is sunny.']);
  expect(s.lines[0]).toMatchObject({ done: true });
});

test('the caller’s words go before the answer they started, even when they are transcribed after it began', () => {
  let s = live();
  s = callReducer(s, ev({ type: 'realtime.speech_started' }));
  s = callReducer(s, ev({ type: 'response.created', response: { id: 'r1', input: [] } }));
  s = callReducer(s, ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'Two meetings.' }));
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: ' What is on today? ' }));
  expect(said(s)).toEqual(['you: What is on today?', 'them: Two meetings.']);
  // the next words while it still answers are an interruption: after it
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u2', transcript: 'Wait.' }));
  expect(said(s)).toEqual(['you: What is on today?', 'them: Two meetings.', 'you: Wait.']);
  // words heard between turns are appended; the same item twice is shown once; nothing said is not a line
  s = callReducer(s, ev({ type: 'response.completed', response: { id: 'r1' } }));
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u3', transcript: 'Thanks.' }));
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u3', transcript: 'Thanks.' }));
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u4', transcript: '  ' }));
  expect(said(s)).toEqual(['you: What is on today?', 'them: Two meetings.', 'you: Wait.', 'you: Thanks.']);
});

test('a turn that already holds the caller’s words takes no more in front of it', () => {
  let s = live();
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'Hello' }));
  s = callReducer(s, ev({ type: 'response.created', response: { id: 'r1', input: [{ type: 'message' }] } }));
  s = callReducer(s, ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'Hi.' }));
  s = callReducer(s, ev({ type: 'realtime.input_transcript.done', item_id: 'u2', transcript: 'Sorry, go on' }));
  expect(said(s)).toEqual(['you: Hello', 'them: Hi.', 'you: Sorry, go on']);
});

test('a tool shows while it runs and once it answered, once per call id', () => {
  let s = live();
  s = callReducer(s, ev({ type: 'response.created', response: { id: 'r1' } }));
  const call = { type: 'function_call', call_id: 'c1', name: 'github__list_pull_requests', arguments: '{}' };
  s = callReducer(s, ev({ type: 'response.output_item.added', response_id: 'r1', item: call }));
  s = callReducer(s, ev({ type: 'response.output_item.added', response_id: 'r1', item: call }));
  expect(said(s)).toEqual(['[github__list_pull_requests…]']);
  s = callReducer(s, ev({ type: 'response.output_item.added', response_id: 'r1', item: { type: 'function_call_output', call_id: 'c1', output: '2' } }));
  expect(said(s)).toEqual(['[github__list_pull_requests]']);
  // a message item is the transcript's, not a tool
  s = callReducer(s, ev({ type: 'response.output_item.added', response_id: 'r1', item: { type: 'message', id: 'm1' } }));
  expect(s.lines).toHaveLength(1);
  expect(toolWords('github__list_pull_requests')).toEqual({ what: 'list pull requests', where: 'github' });
  expect(toolWords('lookup-weather')).toEqual({ what: 'lookup weather', where: '' });
});

test('hanging up ends it in the caller’s words, with its length; nothing after it changes that', () => {
  let s = live(10_000);
  s = callReducer(s, ev({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'And then' }));
  s = callReducer(s, { type: 'local.hungup', at: 10_000 + 92_000 });
  expect([s.phase, s.ending, s.retry]).toEqual(['ended', 'you', false]);
  expect(stateWords(s, 0)).toBe('Call ended · 1:32');
  expect(endWords(s)).toBe('You hung up.');
  expect(s.lines[0]).toMatchObject({ done: true });
  expect(callReducer(s, ev({ type: 'realtime.session.ended', reason: 'error' }))).toBe(s);
  expect(callReducer(s, { type: 'local.closed', at: 1 })).toBe(s);
  expect(callReducer(s, { type: 'local.failed', error: 'x', retry: true, at: 1 })).toBe(s);
});

test('the call’s own reason for ending is said in words, and calling again is offered', () => {
  const cases: [string, string][] = [
    ['budget', 'The call reached its 10-minute limit.'],
    ['device_lost', 'The connection was lost.'],
    ['provider_closed', 'The call dropped on the other end.'],
    ['error', 'Something went wrong during the call.'],
    ['hangup', 'The call ended.'],
    ['', 'The call ended.'],
  ];
  for (const [reason, words] of cases) {
    const s = callReducer(live(), ev({ type: 'realtime.session.ended', reason }, 4000));
    expect([s.phase, endWords(s), s.retry]).toEqual(['ended', words, true]);
  }
  expect(endingOf('budget')).toBe('limit');
  expect(endWords({ ending: 'limit', maxMinutes: null })).toBe('The call reached its time limit.');
});

test('the other side closing with no reason: the limit when the call had run its length, an error after one', () => {
  const t0 = 1_000_000;
  const atLimit = callReducer(live(t0), { type: 'local.closed', at: t0 + 10 * 60_000 - 1000 });
  expect(atLimit.ending).toBe('limit');
  const early = callReducer(live(t0), { type: 'local.closed', at: t0 + 60_000 });
  expect(early.ending).toBe('other');
  const faulted = run([ev({ type: 'error', error: { message: 'x' } }), { type: 'local.closed', at: t0 + 1000 }], live(t0));
  expect(faulted.ending).toBe('error');
  expect(callReducer(live(), { type: 'local.lost', at: 2000 }).ending).toBe('lost');
});

test('a failure is said in words, keeps no transcript open, and says whether calling again can help', () => {
  const s = callReducer(initialCall(), { type: 'local.failed', ...placeError(403, 'realtime_not_enabled'), at: 5 });
  expect([s.phase, s.error, s.retry, stateWords(s, 0)]).toEqual(['failed', 'Calls are turned off on this instance.', false, 'Call failed']);
  expect(callReducer(s, { type: 'local.reset' })).toEqual(initialCall());
});

test('every refusal of a call, and of the microphone, has words that name nothing of how it is built', () => {
  const words = [
    placeError(403, 'realtime_not_enabled'), placeError(404, 'not_found'), placeError(401, ''), placeError(422, 'invalid_input'),
    placeError(429, ''), placeError(503, 'provider_error'), placeError(502, 'provider_error'), placeError(503, 'server_error'),
    micError({ name: 'NotAllowedError' }), micError({ name: 'NotFoundError' }), micError({ name: 'NotReadableError' }), micError(new Error('x')),
  ].map((w) => w.error);
  expect(new Set(words).size).toBe(words.length);
  for (const w of words) {
    expect(w).toMatch(/\.$/);
    expect(w).not.toMatch(/gateway|runner|relay|websocket|socket|azure|token|realtime|harness server|plane|HR_/i);
  }
  expect(placeError(503, 'provider_error').retry).toBe(true);
  expect(placeError(403, 'realtime_not_enabled').retry).toBe(false);
  expect(micError({ name: 'NotAllowedError' }).error).toMatch(/blocked/);
});

test('a length reads as m:ss, and h:mm:ss past an hour', () => {
  expect(clock(0)).toBe('0:00');
  expect(clock(59_999)).toBe('0:59');
  expect(clock(61_000)).toBe('1:01');
  expect(clock(3_725_000)).toBe('1:02:05');
  expect(clock(-5)).toBe('0:00');
});
