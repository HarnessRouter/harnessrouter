// Where a call stands, as the call bar shows it: idle, the microphone, calling, connecting, live, and why it ended
// or failed, in the caller's words. What was said is the task's conversation, not this.
import {
  callReducer, clock, endWords, endingOf, inCall, initialCall, micError, placeError, stateWords,
  type CallAction, type CallState, type ServerEvent,
} from './callState';

const ev = (event: ServerEvent, at = 1000): CallAction => ({ type: 'event', event, at });
const run = (actions: CallAction[], from: CallState = initialCall()) => actions.reduce(callReducer, from);
const live = (at = 1000) => run([{ type: 'local.start' }, { type: 'local.placing' }, { type: 'local.placed', sid: 'sess_1', maxMinutes: 10 },
  ev({ type: 'realtime.session.live' }, at)]);

test('idle until a call starts; then the microphone, calling until it is answered, and live when the call says so', () => {
  let s = initialCall();
  expect([s.phase, inCall(s), stateWords(s)]).toEqual(['idle', false, '']);
  s = callReducer(s, { type: 'local.start' });
  expect([s.phase, inCall(s), stateWords(s)]).toEqual(['mic', true, 'Waiting for your microphone…']);
  s = callReducer(s, { type: 'local.placing' });
  expect(stateWords(s)).toBe('Calling…');
  s = callReducer(s, { type: 'local.placed', sid: 'sess_1', maxMinutes: 10, model: 'gemini-3.8-live' });
  expect([s.phase, s.sid, s.maxMinutes, s.model, stateWords(s)]).toEqual(['connecting', 'sess_1', 10, 'gemini-3.8-live', 'Calling…']);
  s = callReducer(s, ev({ type: 'realtime.session.live' }, 5000));
  expect([s.phase, s.liveAt, stateWords(s)]).toEqual(['live', 5000, 'Live']);
  s = callReducer(s, { type: 'local.muted', muted: true });
  expect(stateWords(s)).toBe('Muted');
});

test('a placed call says the voice it speaks in, and the next call starts without it', () => {
  let s = run([{ type: 'local.start' }, { type: 'local.placed', sid: 's', maxMinutes: 10, model: 'gemini-3.8-live', voice: 'Kore' }]);
  expect([s.model, s.voice]).toEqual(['gemini-3.8-live', 'Kore']);
  s = callReducer(s, { type: 'local.start' });
  expect(s.voice).toBeUndefined();
});

test('a placed call that does not say its limit or its model claims neither', () => {
  const s = run([{ type: 'local.start' }, { type: 'local.placed', sid: 's', maxMinutes: 0 }]);
  expect([s.maxMinutes, s.model]).toEqual([null, null]);
  expect(s.voice).toBeUndefined();
});

test('a new call keeps the task the last one was held in, and nothing else of it', () => {
  const ended = callReducer(live(), { type: 'local.hungup', at: 9000 });
  const again = callReducer({ ...ended, muted: true }, { type: 'local.start' });
  expect(again).toEqual({ ...initialCall(), phase: 'mic', sid: 'sess_1' });
});

test('anything the call plays is live too, should its live event not have come first; the first time counts', () => {
  const s = run([{ type: 'local.start' }, { type: 'local.placed', sid: 's', maxMinutes: 10 }, { type: 'local.heard', at: 7000 }]);
  expect([s.phase, s.liveAt]).toEqual(['live', 7000]);
  expect(callReducer(s, ev({ type: 'realtime.session.live' }, 9000)).liveAt).toBe(7000);
  // a turn's events are the conversation's, and change nothing here
  expect(callReducer(s, ev({ type: 'response.output_text.delta', delta: 'Hi' }))).toBe(s);
  expect(callReducer(s, ev({ type: 'realtime.input_transcript.done', transcript: 'Hi' }))).toBe(s);
});

test('hanging up ends it with nothing to say; nothing after it changes that', () => {
  let s = live(10_000);
  s = callReducer(s, { type: 'local.hungup', at: 10_000 + 92_000 });
  expect([s.phase, s.ending, s.retry, inCall(s), s.endedAt! - s.liveAt!]).toEqual(['ended', 'you', false, false, 92_000]);
  expect(endWords(s)).toBe('');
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
  expect(['max_minutes', 'max_cost_usd', 'provider_lost', 'hangup'].map(endingOf)).toEqual(['limit', 'limit', 'dropped', 'other']);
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

test('a failure is said in words and says whether calling again can help; a reset is idle again', () => {
  const s = run([{ type: 'local.start' }, { type: 'local.failed', ...placeError(403, 'realtime_not_enabled'), at: 5 }]);
  expect([s.phase, s.error, s.retry, inCall(s)]).toEqual(['failed', 'Calls are turned off on this instance.', false, false]);
  expect(callReducer(s, { type: 'local.reset' })).toEqual(initialCall());
  // nothing fails a call that is not on
  expect(callReducer(initialCall(), { type: 'local.failed', error: 'x', retry: true, at: 1 })).toEqual(initialCall());
});

test('a setup that is not a voice one, and an instance that places no calls, are refused with nothing to try again; a busy task can be tried again', () => {
  expect(placeError(409, 'realtime_base_only')).toEqual({ error: 'Only a harness set up for voice takes calls.', retry: false });
  expect(placeError(503, 'realtime_needs_harness')).toEqual({ error: 'This instance cannot place calls.', retry: false });
  expect(placeError(409, 'session_busy')).toMatchObject({ error: expect.stringMatching(/^This task is busy/), retry: true });
});

test('a model that cannot take calls here asks for another, which the picker beside it offers, and can be tried again', () => {
  expect(placeError(422, 'model_unavailable')).toEqual({ error: 'This model can’t take calls right now. Choose another model, then try again.', retry: true });
});

test('every refusal of a call, and of the microphone, has words that name nothing of how it is built', () => {
  const words = [
    placeError(403, 'realtime_not_enabled'), placeError(404, 'not_found'), placeError(401, ''), placeError(422, 'invalid_input'), placeError(422, 'model_unavailable'),
    placeError(409, 'realtime_base_only'), placeError(409, 'session_busy'), placeError(503, 'realtime_needs_harness'),
    placeError(429, ''), placeError(503, 'provider_error'), placeError(502, 'provider_error'), placeError(503, 'server_error'),
    micError({ name: 'NotAllowedError' }), micError({ name: 'NotFoundError' }), micError({ name: 'NotReadableError' }), micError(new Error('x')),
  ].map((w) => w.error);
  expect(new Set(words).size).toBe(words.length);
  for (const w of words) {
    expect(w).toMatch(/\.$/);
    expect(w).not.toMatch(/gateway|runner|relay|websocket|socket|azure|token|realtime|harness server|plane|pipecat|HR_/i);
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
