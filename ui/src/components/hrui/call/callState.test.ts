// Where a call stands, as the call bar shows it: idle, the microphone, calling, connecting, live, and why it ended
// or failed, in the caller's words. What was said is the task's conversation, not this.
import {
  NEEDS_BRAIN, callReducer, clock, endWords, endingOf, inCall, initialCall, micError, placeError, stateWords,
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

// ── a question on the caller's screen (UEP #944) ──

const CHOICE = { id: 'inreq_1', kind: 'choice', prompt: 'Which day?', options: [{ id: 'mon', label: 'Monday' }, { id: 'tue', label: 'Tuesday' }] };
const asking = (item: unknown = CHOICE) => callReducer(live(), ev({ type: 'realtime.input_request', item }));

test('a question the call puts on the screen is held, the same item a task’s question is; a new one takes its place', () => {
  const s = asking();
  expect(s.ask).toEqual({ request: { ...CHOICE, allow_other: false }, state: 'open', shown: '', refused: null });
  const next = callReducer(s, ev({ type: 'realtime.input_request', item: { id: 'inreq_2', kind: 'free_text', prompt: 'Why?' } }));
  expect(next.ask?.request.id).toBe('inreq_2');
  // nothing else of the call changes
  expect({ ...next, ask: null }).toEqual({ ...live(), ask: null });
});

test('an item read strictly: own words only where it says allow_other true, options by their label when they have no id, a form’s questions numbered', () => {
  const s = asking({ id: 'inreq_f', kind: 'form', prompt: 'Two things', questions: [
    { kind: 'choice', prompt: 'Which?', allow_other: 'yes', options: [{ label: 'Red', description: 'Warm' }, { label: 'Blue' }, { nolabel: 1 }] },
    { id: 'q2', kind: 'number', prompt: 'How many?', min: 1, max: 5, allow_other: true },
  ] });
  expect(s.ask?.request.questions).toEqual([
    { id: 'q1', kind: 'choice', prompt: 'Which?', allow_other: false, options: [{ id: 'Red', label: 'Red', description: 'Warm' }, { id: 'Blue', label: 'Blue' }] },
    { id: 'q2', kind: 'number', prompt: 'How many?', min: 1, max: 5, allow_other: true },
  ]);
  // not a question: nothing is held
  for (const item of [null, 'x', { kind: 'choice', prompt: 'p' }, { id: 'inreq_x', prompt: 'p' }]) expect(asking(item).ask).toBeNull();
  // and none once the call is over
  const over = callReducer(live(), { type: 'local.hungup', at: 2 });
  expect(callReducer(over, ev({ type: 'realtime.input_request', item: CHOICE }))).toBe(over);
});

test('the caller’s tap is on its way; the call taking it shows it answered, until it closes', () => {
  let s = callReducer(asking(), { type: 'local.asked', id: 'inreq_1', shown: 'Tuesday' });
  expect(s.ask).toMatchObject({ state: 'sending', shown: 'Tuesday', refused: null });
  // a tap for another question changes nothing
  expect(callReducer(s, { type: 'local.asked', id: 'inreq_9', shown: 'x' })).toBe(s);
  s = callReducer(s, ev({ type: 'realtime.input_response.done', input_request_id: 'inreq_1', answers: { answer: 'tue' }, told: 'Tuesday' }));
  expect(s.ask).toMatchObject({ state: 'answered', shown: 'Tuesday' });
  expect(callReducer(s, { type: 'local.ask_closed', id: 'inreq_9' })).toBe(s);
  expect(callReducer(s, { type: 'local.ask_closed', id: 'inreq_1' }).ask).toBeNull();
});

test('an answer that did not fit keeps the question, with the call’s words; the next tap puts them away', () => {
  let s = callReducer(asking(), { type: 'local.asked', id: 'inreq_1', shown: 'Tuesday' });
  s = callReducer(s, ev({ type: 'realtime.input_response.refused', input_request_id: 'inreq_1', code: 'input_response_invalid', param: 'answer', message: 'Pick a day this week.' }));
  expect(s.ask).toMatchObject({ state: 'open', refused: { message: 'Pick a day this week.', param: 'answer' } });
  // a refusal for another question is not this one's
  expect(callReducer(s, ev({ type: 'realtime.input_response.refused', input_request_id: 'inreq_9', message: 'x' }))).toBe(s);
  s = callReducer(s, { type: 'local.asked', id: 'inreq_1', shown: 'Monday' });
  expect(s.ask).toMatchObject({ state: 'sending', refused: null });
  // an open question is never closed by the timer that closes an answered one
  expect(callReducer(asking(), { type: 'local.ask_closed', id: 'inreq_1' }).ask).not.toBeNull();
});

test('the question goes when the call closes it (asked again in its place), and with the call however it ends', () => {
  const s = asking();
  expect(callReducer(s, ev({ type: 'realtime.input_request.closed', input_request_id: 'inreq_9', reason: 'replaced' }))).toBe(s);
  expect(callReducer(s, ev({ type: 'realtime.input_request.closed', input_request_id: 'inreq_1', reason: 'replaced' })).ask).toBeNull();
  expect(callReducer(s, ev({ type: 'realtime.session.ended', reason: 'hangup' })).ask).toBeNull();
  expect(callReducer(s, { type: 'local.hungup', at: 2 }).ask).toBeNull();
  expect(callReducer(s, { type: 'local.lost', at: 2 }).ask).toBeNull();
  expect(callReducer(s, { type: 'local.failed', error: 'x', retry: true, at: 2 }).ask).toBeNull();
  // a dropped connection being brought back keeps it
  expect(callReducer(s, { type: 'local.reconnecting' }).ask).toBe(s.ask);
});

test('a voice model with no brain model is refused in the service’s words, with Settings as the way on; plain words only', () => {
  const said = 'Choose a brain model in this agent’s settings to call gpt-live-1.2';
  expect(placeError(422, 'brain_model_required', said)).toEqual({ error: `${said}.`, retry: true, fix: 'brain' });
  // no words, or words that name how it is built: the console's own sentence
  expect(placeError(422, 'brain_model_required').error).toBe(NEEDS_BRAIN);
  expect(placeError(422, 'brain_model_required', 'The relay has no brain for this tenant.').error).toBe(NEEDS_BRAIN);
  expect(NEEDS_BRAIN).not.toMatch(/gateway|runner|relay|socket|azure|token|realtime|plane|pipecat|—/i);
  // the failure keeps the way on; a new call and a reset put it away
  const s = run([{ type: 'local.start' }, { type: 'local.failed', ...placeError(422, 'brain_model_required', said), at: 5 }]);
  expect([s.phase, s.fix, s.retry]).toEqual(['failed', 'brain', true]);
  expect(callReducer(s, { type: 'local.start' }).fix).toBeUndefined();
  expect(callReducer(s, { type: 'local.reset' })).toEqual(initialCall());
  // every other refusal has none
  expect(placeError(422, 'model_unavailable')).not.toHaveProperty('fix');
});
