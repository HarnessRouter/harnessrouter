// One call from the console, against stand-ins for the microphone, the audio, the service, the task's events and the
// socket: the microphone first (a call nobody can speak on is never placed), the call placed in a new task or the
// open one, the task's turn events to the conversation and the call's own to the bar (never its resume token), its
// audio both ways, and every way it ends closing the socket as a hang-up, closing the events, metering the call and
// letting go of the microphone.
const harnessFetch = jest.fn();
jest.mock('@/lib/hfetch', () => ({ harnessFetch: (...a: unknown[]) => harnessFetch(...a) }));
jest.mock('@/lib/harness', () => ({ gwHeaders: () => ({ 'content-type': 'application/json' }), basesDoc: jest.fn() }));

import { BRANCH_REFUSED } from '@/lib/conversation';
import type { CallAudio } from './callAudio';
import { callReducer, initialCall, type CallAction, type ServerEvent } from './callState';
import { ANSWERED_MS, CALLER_LANGUAGES_MAX, LIVE_WAIT_MS, VoiceCall, callerLanguages, connectAddress, placeCall, readCallEvents, voiceCallsOffered, type CallDeps, type Placed } from './voiceCall';

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState = 0;
  binaryType = '';
  bufferedAmount = 0;
  sent: (string | ArrayBuffer)[] = [];
  closedWith: number | null = null;
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(d: string | ArrayBuffer) { if (this.readyState !== 1) throw new Error('not open'); this.sent.push(d); }
  close(code?: number) { this.closedWith = code ?? 1005; this.readyState = 3; }
  // the other side
  open() { this.readyState = 1; this.onopen?.(); }
  text(e: unknown) { this.onmessage?.({ data: JSON.stringify(e) }); }
  bytes(n: number) { this.onmessage?.({ data: new ArrayBuffer(n) }); }
  drop(code: number) { this.readyState = 3; this.onclose?.({ code }); }
  events() { return this.sent.filter((d): d is string => typeof d === 'string').map((d) => JSON.parse(d).type); }
}

function track() { return { enabled: true, stopped: false, stop() { this.stopped = true; } }; }
type Track = ReturnType<typeof track>;

/** The task's events feed, as the call reads it: each read is one open feed, ended by the test or by the call. */
interface Feed { sid: string; on: (ev: ServerEvent) => void; signal: AbortSignal; end: (fail?: boolean) => void }

function world(over: Partial<{ placed: Placed; mic: () => Promise<unknown>; sessionId: string; model: string; voice: string; branchFrom: string }> = {}) {
  FakeSocket.all = [];
  const tracks: Track[] = [track()];
  const stream = { getTracks: () => tracks, getAudioTracks: () => tracks } as unknown as MediaStream;
  const audio = { played: 0, cleared: 0, closed: 0, muted: false, level: 0.5, onFrame: null as null | ((f: ArrayBuffer) => void) };
  const actions: CallAction[] = [];
  const ended: string[] = [];
  const placed: (string | null | undefined)[][] = [];
  const feeds: Feed[] = [];
  const turns: ServerEvent[] = [];
  const deps: CallDeps = {
    getUserMedia: jest.fn(() => (over.mic ? over.mic() : Promise.resolve(stream))) as unknown as CallDeps['getUserMedia'],
    startAudio: async (_s, onFrame) => {
      audio.onFrame = onFrame;
      return {
        play: () => { audio.played += 1; }, clear: () => { audio.cleared += 1; },
        setMuted: (m: boolean) => { audio.muted = m; }, close: () => { audio.closed += 1; for (const t of tracks) t.stop(); },
        level: () => audio.level,
      } as CallAudio;
    },
    placeCall: async (hid, sid, model, voice, branchFrom) => {
      placed.push(branchFrom !== undefined ? [hid, sid, model, voice, branchFrom]
        : voice !== undefined ? [hid, sid, model, voice] : model === undefined ? [hid, sid] : [hid, sid, model]);
      return over.placed || { ok: true, sid: 'sess_1', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'tok-1', maxMinutes: 10 };
    },
    endCall: (sid) => { ended.push(sid); },
    events: (sid, on, signal) => new Promise<void>((ok, no) => {
      const f: Feed = { sid, on, signal, end: (fail) => (fail ? no(new Error('dropped')) : ok()) };
      signal.addEventListener('abort', () => ok());
      feeds.push(f);
    }),
    socket: (url) => new FakeSocket(url) as unknown as WebSocket,
    now: () => 1000,
  };
  const call = new VoiceCall('chrn_a', (a) => actions.push(a), deps, { sessionId: over.sessionId, model: over.model, voice: over.voice, branchFrom: over.branchFrom, onTurn: (ev) => turns.push(ev) });
  calls.push(call);
  return { call, deps, tracks, audio, actions, ended, placed, feeds, turns, types: () => actions.map((a) => (a.type === 'event' ? a.event.type : a.type)) };
}

const settle = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };
const calls: VoiceCall[] = [];

afterEach(() => { for (const c of calls.splice(0)) c.dispose(); jest.useRealTimers(); harnessFetch.mockReset(); });

test('the call is placed once the microphone is granted, its task’s events are read, and it connects with its token', async () => {
  const w = world();
  await w.call.start();
  expect(w.deps.getUserMedia).toHaveBeenCalledWith({ audio: expect.objectContaining({ channelCount: 1, echoCancellation: true }) });
  expect(w.placed).toEqual([['chrn_a', null, null]]);           // a new task, on the setup's own model
  expect(w.feeds.map((f) => f.sid)).toEqual(['sess_1']);
  expect(FakeSocket.all.map((s) => s.url)).toEqual(['wss://voice.example/v1/realtime/connect?token=tok-1']);
  expect(FakeSocket.all[0].binaryType).toBe('arraybuffer');
  expect(w.types()).toEqual(['local.placing', 'local.placed']);
  expect(w.actions[1]).toEqual({ type: 'local.placed', sid: 'sess_1', maxMinutes: 10 });
});

test('a call in an open task goes on in it', async () => {
  const w = world({ sessionId: 'sess_open' });
  await w.call.start();
  expect(w.placed).toEqual([['chrn_a', 'sess_open', null]]);
});

test('a call is placed on the model chosen for it, and says the model placing it answered', async () => {
  const w = world({ sessionId: 'sess_open', model: 'gemini-3.8-live',
    placed: { ok: true, sid: 'sess_open', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'tok-1', maxMinutes: 10, model: 'gemini-3.8-live' } });
  await w.call.start();
  expect(w.placed).toEqual([['chrn_a', 'sess_open', 'gemini-3.8-live']]);
  expect(w.actions[1]).toEqual({ type: 'local.placed', sid: 'sess_open', maxMinutes: 10, model: 'gemini-3.8-live' });
});

test('a call is placed in the voice chosen for it, and says the voice placing it answered', async () => {
  const w = world({ sessionId: 'sess_open', model: 'gemini-3.8-live', voice: 'Kore',
    placed: { ok: true, sid: 'sess_open', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'tok-1', maxMinutes: 10, model: 'gemini-3.8-live', voice: 'Kore' } });
  await w.call.start();
  expect(w.placed).toEqual([['chrn_a', 'sess_open', 'gemini-3.8-live', 'Kore']]);
  expect(w.actions[1]).toEqual({ type: 'local.placed', sid: 'sess_open', maxMinutes: 10, model: 'gemini-3.8-live', voice: 'Kore' });
});

test('the task’s turn events go to the conversation, the call’s own to the bar, and its end ends the call', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.bytes(4800);
  const feed = w.feeds[0];
  feed.on({ type: 'realtime.input_transcript.done', transcript: 'What is on today?' });
  feed.on({ type: 'response.created', response: { id: 'r1' } });
  feed.on({ type: 'response.output_text.delta', delta: 'Two meetings.' });
  feed.on({ type: 'response.completed', response: { id: 'r1' } });
  expect(w.turns.map((e) => e.type)).toEqual(['realtime.input_transcript.done', 'response.created', 'response.output_text.delta', 'response.completed']);
  expect(w.types()).toEqual(['local.placing', 'local.placed', 'local.heard']);
  feed.on({ type: 'realtime.session.ended', reason: 'budget' });
  expect(w.types().at(-1)).toBe('realtime.session.ended');
  expect(ws.closedWith).toBe(1000);
  expect(w.ended).toEqual(['sess_1']);
  expect(feed.signal.aborted).toBe(true);
  // nothing after the end reaches anyone
  feed.on({ type: 'response.created', response: { id: 'r2' } });
  expect(w.turns).toHaveLength(4);
});

test('a feed that drops is read again while the call is on, and not once it is over', async () => {
  jest.useFakeTimers();
  const w = world();
  await w.call.start();
  FakeSocket.all[0].open();
  w.feeds[0].end(true);
  await settle();
  expect(w.feeds).toHaveLength(1);
  jest.advanceTimersByTime(1000);
  await settle();
  expect(w.feeds).toHaveLength(2);
  w.feeds[1].end();                               // ended with nothing said: the next wait is longer
  await settle();
  jest.advanceTimersByTime(1000);
  await settle();
  expect(w.feeds).toHaveLength(2);
  jest.advanceTimersByTime(1000);
  await settle();
  expect(w.feeds).toHaveLength(3);
  w.call.hangUp();
  expect(w.feeds[2].signal.aborted).toBe(true);
  jest.advanceTimersByTime(60_000);
  await settle();
  expect(w.feeds).toHaveLength(3);
});

test('a feed read again sends the call from its first event: what was handed on already is not handed on twice', async () => {
  jest.useFakeTimers();
  const w = world();
  await w.call.start();
  FakeSocket.all[0].open();
  const all = [
    { type: 'realtime.session.live', sequence_number: 0 },
    { type: 'realtime.input_transcript.done', transcript: 'Hi', response_id: null, sequence_number: 1 },
    { type: 'response.created', response_id: 'r1', response: { id: 'r1' }, sequence_number: 2 },
    { type: 'response.output_text.delta', response_id: 'r1', delta: 'Hello', sequence_number: 3 },
  ];
  for (const e of all.slice(0, 3)) w.feeds[0].on(e);
  w.feeds[0].end(true);
  await settle();
  jest.advanceTimersByTime(1000);
  await settle();
  for (const e of all) w.feeds[1].on(e);
  expect(w.turns.map((e) => `${e.type}#${e.sequence_number}`)).toEqual([
    'realtime.input_transcript.done#1', 'response.created#2', 'response.output_text.delta#3']);
  expect(w.types().filter((t) => t === 'realtime.session.live')).toHaveLength(1);
});

test('the feed saying no call is live is not this call’s end: it is read again; an error is the call’s and the turn’s', async () => {
  jest.useFakeTimers();
  const w = world();
  await w.call.start();
  FakeSocket.all[0].open();
  w.feeds[0].on({ type: 'realtime.session.ended', reason: 'no_call' });
  expect(w.ended).toEqual([]);
  expect(w.feeds[0].signal.aborted).toBe(true);
  await settle();
  jest.advanceTimersByTime(1000);
  await settle();
  expect(w.feeds).toHaveLength(2);
  w.feeds[1].on({ type: 'error', code: 'provider_error', message: 'x' });
  expect(w.types().at(-1)).toBe('error');
  expect(w.turns.at(-1)?.type).toBe('error');
  w.feeds[1].on({ type: 'realtime.session.ended', reason: 'hangup' });
  expect(w.ended).toEqual(['sess_1']);
});

test('the microphone’s level is the audio’s, and nothing while muted or once over', async () => {
  const w = world();
  expect(w.call.level()).toBe(0);
  await w.call.start();
  FakeSocket.all[0].open();
  expect(w.call.level()).toBe(0.5);
  w.call.setMuted(true);
  expect(w.call.level()).toBe(0);
  w.call.setMuted(false);
  w.call.hangUp();
  expect(w.call.level()).toBe(0);
});

test('a microphone that is refused places no call, and says so', async () => {
  const w = world({ mic: () => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' })) });
  await w.call.start();
  expect(w.placed).toEqual([]);
  expect(FakeSocket.all).toHaveLength(0);
  const f = w.actions.find((a) => a.type === 'local.failed');
  expect(f).toMatchObject({ error: expect.stringMatching(/Microphone access is blocked/), retry: true });
});

test('the task left while the browser asked for the microphone: it is let go the moment it is given, and no call is placed', async () => {
  let give: (s: unknown) => void = () => {};
  const w = world({ mic: () => new Promise((ok) => { give = ok; }) });
  const started = w.call.start();
  w.call.dispose();
  give({ getTracks: () => w.tracks, getAudioTracks: () => w.tracks });
  await started;
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.placed).toEqual([]);
  expect(w.actions).toEqual([]);
});

test('a call the service refused frees the microphone and says why', async () => {
  const w = world({ placed: { ok: false, error: 'Calls are turned off on this instance.', retry: false } });
  await w.call.start();
  expect(w.audio.closed).toBe(1);
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.actions.at(-1)).toMatchObject({ type: 'local.failed', error: 'Calls are turned off on this instance.', retry: false });
  expect(w.ended).toEqual([]);                      // nothing was started, so nothing to end
});

test('the call’s events reach the bar, its audio plays and is dropped when cut off, and its resume token stays here', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.resume_token', token: 'SECRET-resume' });
  ws.text({ type: 'realtime.session.live', session_id: 's', tools: [] });
  ws.bytes(4800);
  ws.bytes(4800);
  ws.text({ type: 'realtime.output_audio.cleared' });
  ws.text({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'Hi' });
  expect(w.audio.played).toBe(2);
  expect(w.audio.cleared).toBe(1);
  expect(w.types()).toEqual(['local.placing', 'local.placed', 'local.heard', 'realtime.session.live', 'realtime.input_transcript.done']);
  expect(JSON.stringify(w.actions)).not.toContain('SECRET-resume');
  // text that is not an event is left alone
  ws.onmessage?.({ data: 'not json' });
  ws.text([1, 2]);
  expect(w.actions).toHaveLength(5);
});

test('words typed during the call go out on it as the caller’s (realtime.input.text); nothing before it is open or after it ends', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  expect(w.call.typeText('Can I move it to Friday?')).toBe(false);   // not open yet: kept by the box, not lost
  ws.open();
  expect(w.call.typeText('   ')).toBe(false);                         // nothing to say
  expect(w.call.typeText('  Can I move it to Friday?  ')).toBe(true);
  const typed = ws.sent.filter((d): d is string => typeof d === 'string').map((d) => JSON.parse(d));
  expect(typed).toEqual([{ type: 'realtime.input.text', text: 'Can I move it to Friday?' }]);
  w.call.hangUp();
  expect(w.call.typeText('one more')).toBe(false);
});

test('the microphone goes out on the open socket, and nothing goes while muted, which the call is told', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  const frame = new ArrayBuffer(4800);
  w.audio.onFrame?.(frame);                         // before the socket opens: dropped
  ws.open();
  w.audio.onFrame?.(frame);
  expect(ws.sent.filter((d) => d instanceof ArrayBuffer)).toHaveLength(1);
  w.call.setMuted(true);
  w.audio.onFrame?.(frame);
  expect(ws.sent.filter((d) => d instanceof ArrayBuffer)).toHaveLength(1);
  expect(w.audio.muted).toBe(true);
  w.call.setMuted(false);
  w.audio.onFrame?.(frame);
  expect(ws.sent.filter((d) => d instanceof ArrayBuffer)).toHaveLength(2);
  expect(ws.events()).toEqual(['realtime.input.mute', 'realtime.input.unmute']);
  // a link too slow for the call loses audio, not the page's memory
  ws.bufferedAmount = 10_000_000;
  w.audio.onFrame?.(frame);
  expect(ws.sent.filter((d) => d instanceof ArrayBuffer)).toHaveLength(2);
});

test('hanging up tells the call, closes the socket with 1000, meters the call and lets go of the microphone, once', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.live' });
  w.call.hangUp();
  w.call.hangUp();
  w.call.dispose();
  expect(ws.events()).toEqual(['realtime.session.end']);
  expect(ws.closedWith).toBe(1000);
  expect(w.ended).toEqual(['sess_1']);
  expect(w.audio.closed).toBe(1);
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.types().filter((t) => t === 'local.hungup')).toHaveLength(1);
});

test('the bar going away ends a call in progress the same way, saying nothing more to it', async () => {
  const w = world();
  await w.call.start();
  FakeSocket.all[0].open();
  const n = w.actions.length;
  w.call.dispose();
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(w.ended).toEqual(['sess_1']);
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.actions).toHaveLength(n);
});

test('the other side ending the call (1000) is an end the bar is told of, and the call is metered', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.live' });
  ws.drop(1000);
  expect(w.types().at(-1)).toBe('local.closed');
  expect(w.ended).toEqual(['sess_1']);
  expect(w.audio.closed).toBe(1);
});

test('the call’s own end event ends it here too', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.live' });
  ws.text({ type: 'realtime.session.ended', reason: 'budget' });
  expect(w.types().at(-1)).toBe('realtime.session.ended');
  expect(ws.closedWith).toBe(1000);
  expect(w.ended).toEqual(['sess_1']);
});

test('a socket that drops mid-call comes back to the same call with its resume token; three tries that fail and the call is lost', async () => {
  jest.useFakeTimers();
  const w = world();
  await w.call.start();
  let ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.resume_token', token: 'r1' });
  ws.text({ type: 'realtime.session.live' });
  ws.drop(1006);
  expect(w.types().at(-1)).toBe('local.reconnecting');
  jest.advanceTimersByTime(1000);
  ws = FakeSocket.all.at(-1)!;
  expect(ws.url).toBe('wss://voice.example/v1/realtime/connect?token=r1');
  ws.open();
  ws.text({ type: 'realtime.session.resume_token', token: 'r2' });
  expect(w.types().at(-1)).toBe('local.heard');     // back: live again, and the next drop has its tries anew
  expect(w.ended).toEqual([]);
  ws.drop(1006);
  // tries that never get back keep the token they have: 1 s, 2 s, 3 s apart
  for (const wait of [1000, 2000, 3000]) {
    jest.advanceTimersByTime(wait);
    ws = FakeSocket.all.at(-1)!;
    expect(ws.url).toContain('token=r2');
    ws.drop(1006);
  }
  expect(FakeSocket.all).toHaveLength(5);
  expect(w.types().at(-1)).toBe('local.lost');
  expect(w.ended).toEqual(['sess_1']);
  expect(w.tracks[0].stopped).toBe(true);
});

test('a connection the call took back sends nothing, not even the mute, until its new resume token arrives', async () => {
  jest.useFakeTimers();
  const w = world();
  await w.call.start();
  let ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.resume_token', token: 'r1' });
  ws.text({ type: 'realtime.session.live' });
  w.call.setMuted(true);
  ws.drop(1006);
  jest.advanceTimersByTime(1000);
  ws = FakeSocket.all.at(-1)!;
  ws.open();
  w.call.setMuted(false);
  w.call.setMuted(true);
  const frame = new ArrayBuffer(4800);
  w.call.setMuted(false);
  w.audio.onFrame?.(frame);
  expect(ws.sent).toHaveLength(0);                  // the old token would be spent by any first message
  w.call.setMuted(true);
  ws.text({ type: 'realtime.session.resume_token', token: 'r2' });
  expect(ws.events()).toEqual(['realtime.input.mute']);   // the held mute goes once the token is in
  w.call.setMuted(false);
  w.audio.onFrame?.(frame);
  expect(ws.sent.filter((d) => d instanceof ArrayBuffer)).toHaveLength(1);
});

test('a socket that never opens, or opens and never goes live, fails the call in words and ends it', async () => {
  jest.useFakeTimers();
  const a = world();
  await a.call.start();
  FakeSocket.all[0].drop(1006);
  expect(a.actions.at(-1)).toMatchObject({ type: 'local.failed', error: 'The call could not connect. Try again.', retry: true });
  expect(a.ended).toEqual(['sess_1']);

  const b = world();
  await b.call.start();
  FakeSocket.all[0].open();
  jest.advanceTimersByTime(LIVE_WAIT_MS);
  expect(b.actions.at(-1)).toMatchObject({ type: 'local.failed', error: 'The call did not connect. Try again.' });
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(b.ended).toEqual(['sess_1']);
});

test('a call placed after the task was left is ended at once', async () => {
  let answer: (p: Placed) => void = () => {};
  const w = world();
  w.deps.placeCall = () => new Promise((ok) => { answer = ok; });
  const call = new VoiceCall('chrn_a', () => {}, w.deps);
  const started = call.start();
  await settle();
  call.dispose();
  answer({ ok: true, sid: 'sess_late', connectUrl: 'wss://v/x', token: 't', maxMinutes: 10 });
  await started;
  expect(w.ended).toEqual(['sess_late']);
  expect(FakeSocket.all).toHaveLength(0);
});

// ── a question on the caller's screen (UEP #944) ──

const ITEM = { id: 'inreq_1', kind: 'choice', prompt: 'Which day?', options: [{ id: 'mon', label: 'Monday' }, { id: 'tue', label: 'Tuesday' }] };
const FORM_ITEM = { id: 'inreq_f', kind: 'form', prompt: 'Two things', questions: [
  { id: 'q1', kind: 'confirm', prompt: 'Start now?' }, { id: 'q2', kind: 'free_text', prompt: 'Which day?' }] };
async function liveCall() {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.resume_token', token: 'r1' });
  ws.text({ type: 'realtime.session.live' });
  const sent = () => ws.sent.filter((d): d is string => typeof d === 'string').map((d) => JSON.parse(d));
  return { ...w, ws, sent, state: () => w.actions.reduce(callReducer, callReducer(initialCall(), { type: 'local.start' })) };
}

test('each of the call’s four question events reaches the bar, and the question stands, is refused, is answered and is closed', async () => {
  const w = await liveCall();
  w.ws.text({ type: 'realtime.input_request', item: ITEM });
  expect(w.types().at(-1)).toBe('realtime.input_request');
  expect(w.state().ask).toMatchObject({ request: { id: 'inreq_1', prompt: 'Which day?' }, state: 'open' });
  w.ws.text({ type: 'realtime.input_response.refused', input_request_id: 'inreq_1', code: 'input_response_invalid', param: 'answer', message: 'Pick one of the days.' });
  expect(w.types().at(-1)).toBe('realtime.input_response.refused');
  expect(w.state().ask?.refused).toEqual({ message: 'Pick one of the days.', param: 'answer' });
  w.ws.text({ type: 'realtime.input_response.done', input_request_id: 'inreq_1', answers: { answer: 'tue' }, told: 'Tuesday' });
  expect(w.types().at(-1)).toBe('realtime.input_response.done');
  expect(w.state().ask?.state).toBe('answered');
  w.ws.text({ type: 'realtime.input_request', item: { ...ITEM, id: 'inreq_2' } });
  w.ws.text({ type: 'realtime.input_request.closed', input_request_id: 'inreq_2', reason: 'replaced' });
  expect(w.types().at(-1)).toBe('realtime.input_request.closed');
  expect(w.state().ask).toBeNull();
  // none of it is a turn of the conversation's, and the call is still on
  expect(w.turns).toEqual([]);
  expect(w.ended).toEqual([]);
});

test('the caller’s answer goes out on the call as realtime.input_response: a single answer, a form’s answers, and Skip as null', async () => {
  const w = await liveCall();
  w.ws.text({ type: 'realtime.input_request', item: ITEM });
  expect(w.call.answer('inreq_1', { answer: 'tue' }, 'Tuesday')).toBe(true);
  w.ws.text({ type: 'realtime.input_request', item: FORM_ITEM });
  expect(w.call.answer('inreq_f', { answers: { q1: 'yes', q2: null } }, 'Start now?: Yes\nWhich day?: Skipped')).toBe(true);
  w.ws.text({ type: 'realtime.input_request', item: { ...ITEM, id: 'inreq_3' } });
  expect(w.call.answer('inreq_3', { answer: null }, 'Skipped')).toBe(true);
  expect(w.sent()).toEqual([
    { type: 'realtime.input_response', input_request_id: 'inreq_1', answer: 'tue' },
    { type: 'realtime.input_response', input_request_id: 'inreq_f', answers: { q1: 'yes', q2: null } },
    { type: 'realtime.input_response', input_request_id: 'inreq_3', answer: null },
  ]);
  // each tap is on its way, in words for the card
  expect(w.actions.filter((a) => a.type === 'local.asked')).toEqual([
    { type: 'local.asked', id: 'inreq_1', shown: 'Tuesday' },
    { type: 'local.asked', id: 'inreq_f', shown: 'Start now?: Yes\nWhich day?: Skipped' },
    { type: 'local.asked', id: 'inreq_3', shown: 'Skipped' },
  ]);
  expect(w.state().ask?.state).toBe('sending');
});

test('an answer is sent only on a live connection: not while it is being brought back, nor once the call is over', async () => {
  jest.useFakeTimers();
  const w = await liveCall();
  w.ws.text({ type: 'realtime.input_request', item: ITEM });
  w.ws.drop(1006);
  expect(w.call.answer('inreq_1', { answer: 'mon' }, 'Monday')).toBe(false);
  jest.advanceTimersByTime(1000);
  const back = FakeSocket.all.at(-1)!;
  back.open();
  expect(w.call.answer('inreq_1', { answer: 'mon' }, 'Monday')).toBe(false);     // its new resume token not in yet
  expect(back.sent).toEqual([]);
  back.text({ type: 'realtime.session.resume_token', token: 'r2' });
  expect(w.call.answer('inreq_1', { answer: 'mon' }, 'Monday')).toBe(true);
  w.call.hangUp();
  expect(w.call.answer('inreq_1', { answer: 'mon' }, 'Monday')).toBe(false);
  expect(w.call.answer('', { answer: 'mon' }, 'Monday')).toBe(false);
});

test('an answered question closes a moment after the call took it; the call’s end takes it at once, and no close follows', async () => {
  jest.useFakeTimers();
  const w = await liveCall();
  w.ws.text({ type: 'realtime.input_request', item: ITEM });
  w.call.answer('inreq_1', { answer: 'tue' }, 'Tuesday');
  w.ws.text({ type: 'realtime.input_response.done', input_request_id: 'inreq_1', answers: { answer: 'tue' }, told: 'Tuesday' });
  expect(w.state().ask).toMatchObject({ state: 'answered', shown: 'Tuesday' });
  jest.advanceTimersByTime(ANSWERED_MS - 1);
  expect(w.state().ask).not.toBeNull();
  jest.advanceTimersByTime(1);
  expect(w.actions.at(-1)).toEqual({ type: 'local.ask_closed', id: 'inreq_1' });
  expect(w.state().ask).toBeNull();

  // a question still standing when the call ends goes with it
  w.ws.text({ type: 'realtime.input_request', item: { ...ITEM, id: 'inreq_2' } });
  w.ws.text({ type: 'realtime.input_response.done', input_request_id: 'inreq_2', answers: {}, told: '' });
  w.ws.text({ type: 'realtime.session.ended', reason: 'hangup' });
  expect(w.state().ask).toBeNull();
  const n = w.actions.length;
  jest.advanceTimersByTime(ANSWERED_MS);
  expect(w.actions).toHaveLength(n);
});

// ── the service ──

const answer = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body }) as unknown as Response;

const CONNECT = { transport: 'websocket', url: 'wss://voice.example/v1/realtime/connect', token: 'c', expires_at: '2026-11-30T10:02:00Z' };
// the caller's time zone, as the browser says it: every call names it (the service tells the model the date there)
const zoneIs = (timeZone: string | undefined) => {
  const real = Intl.DateTimeFormat.prototype.resolvedOptions;
  return jest.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions')
    .mockImplementation(function (this: Intl.DateTimeFormat) { return { ...real.call(this), timeZone } as Intl.ResolvedDateTimeFormatOptions; });
};
let zone: jest.SpyInstance;
// the caller's languages, as the browser lists them (navigator.languages, else navigator.language): none here unless a
// test says, so each body above them reads as it did before calls named them. These tests run in Node, which has a
// global navigator only from Node 21, so a stand-in is put in its place and the original (or its absence) restored.
const realNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
const langsAre = (languages: readonly string[] | undefined, language = '') => {
  Object.defineProperty(globalThis, 'navigator', { configurable: true, writable: true, value: { languages, language } });
  return { mockRestore: () => undefined };
};
let langs: { mockRestore: () => void }[] = [];
beforeEach(() => { zone = zoneIs('Europe/Paris'); langs = [langsAre([])]; });
afterEach(() => {
  zone.mockRestore();
  if (realNavigator) Object.defineProperty(globalThis, 'navigator', realNavigator);
  else delete (globalThis as { navigator?: unknown }).navigator;
});

test('placing a call posts to the harness’s call route, in a new task or the open one, and reads where to connect', async () => {
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT, max_minutes: 10 }));
  await expect(placeCall('chrn_a b')).resolves.toEqual({ ok: true, sid: 'sess_9', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'c', maxMinutes: 10 });
  expect(harnessFetch).toHaveBeenCalledWith('/api/harness/v1/harnesses/chrn_a%20b/realtime/sessions', expect.objectContaining({ method: 'POST', body: '{"time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await expect(placeCall('h', 'sess_9')).resolves.toMatchObject({ ok: true, sid: 'sess_9', maxMinutes: 0 });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({ body: '{"session_id":"sess_9","time_zone":"Europe/Paris"}' }));
});

test('a call names its model when one was chosen, none when the setup’s own is meant, and reads the one it is on', async () => {
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT, max_minutes: 10, model: 'gemini-3.8-live' }));
  await expect(placeCall('h', 'sess_9', 'gemini-3.8-live')).resolves.toMatchObject({ ok: true, model: 'gemini-3.8-live' });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"session_id":"sess_9","model":"gemini-3.8-live","time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_n', connect: CONNECT }));
  await expect(placeCall('h', null, '')).resolves.not.toHaveProperty('model');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({ body: '{"time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(422, { error: { code: 'model_unavailable', message: 'x', param: 'model' } }));
  await expect(placeCall('h', 'sess_9', 'gpt-5.4')).resolves.toEqual({ ok: false, error: 'This model can’t take calls right now. Choose another model, then try again.', retry: true });
});

test('a call names its voice when one was chosen, none when the setup’s own is meant, and reads the one it speaks in', async () => {
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT, model: 'gpt-realtime-2.1', voice: 'cedar' }));
  await expect(placeCall('h', 'sess_9', 'gpt-realtime-2.1', 'cedar')).resolves.toMatchObject({ ok: true, model: 'gpt-realtime-2.1', voice: 'cedar' });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"session_id":"sess_9","model":"gpt-realtime-2.1","voice":"cedar","time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_n', connect: CONNECT }));
  await expect(placeCall('h', null, '', '')).resolves.not.toHaveProperty('voice');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({ body: '{"time_zone":"Europe/Paris"}' }));
  // a voice the model does not have: said in words, and another can be chosen
  harnessFetch.mockResolvedValueOnce(answer(422, { error: { code: 'voice_unavailable', message: 'x', param: 'voice' } }));
  await expect(placeCall('h', 'sess_9', 'gemini-3.8-live', 'marin')).resolves.toEqual({ ok: false, error: 'This model doesn’t have that voice. Choose another voice, then try again.', retry: true });
});

test('a call names the caller’s time zone as the browser says it, and none where the browser says none', async () => {
  zone.mockRestore();
  zone = zoneIs('America/Los_Angeles');
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h', 'sess_9', 'gpt-realtime-2.1');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"session_id":"sess_9","model":"gpt-realtime-2.1","time_zone":"America/Los_Angeles"}' }));
  zone.mockRestore();
  zone = zoneIs(undefined);
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h', 'sess_9');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({ body: '{"session_id":"sess_9"}' }));
});

test('a call names the caller’s languages as the browser lists them, a hint for the transcript, and none where it lists none', async () => {
  langs.forEach((l) => l.mockRestore());
  langs = [langsAre(['en-US', ' en ', 'en-US', 'es-MX', 'fr', 'de'])];
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h', 'sess_9', 'gemini-3.8-live');
  // trimmed, each once, every one of them, after the time zone
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({
    body: '{"session_id":"sess_9","model":"gemini-3.8-live","time_zone":"Europe/Paris","languages":["en-US","en","es-MX","fr","de"]}' }));
  // a browser that lists no languages: its one language
  langs.forEach((l) => l.mockRestore());
  langs = [langsAre([], 'pt-BR')];
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"time_zone":"Europe/Paris","languages":["pt-BR"]}' }));
  // none at all: no languages key, the time zone as before
  langs.forEach((l) => l.mockRestore());
  langs = [langsAre(undefined, '')];
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions', expect.objectContaining({ body: '{"time_zone":"Europe/Paris"}' }));
});

test('a browser that lists more languages than a call takes names the first 32, so the call is never refused for it', () => {
  langs.forEach((l) => l.mockRestore());
  const many = Array.from({ length: 40 }, (_, i) => `en-${String.fromCharCode(65 + Math.floor(i / 26))}${String.fromCharCode(65 + (i % 26))}`);
  langs = [langsAre(many)];
  expect(callerLanguages()).toEqual(many.slice(0, CALLER_LANGUAGES_MAX));
  expect(CALLER_LANGUAGES_MAX).toBe(32);
});

test('a language the service would not take is left out, so a call is never refused for how a browser writes one', () => {
  langs.forEach((l) => l.mockRestore());
  langs = [langsAre(['en-US-u-ca-gregory', 'i-klingon', '', 'es-419', 'zh-Hans-CN'])];
  expect(callerLanguages()).toEqual(['es-419', 'zh-Hans-CN']);
  langs.forEach((l) => l.mockRestore());
  langs = [langsAre(['x'])];
  expect(callerLanguages()).toEqual([]);
});

test('a setup that is not a voice one is refused in words', async () => {
  harnessFetch.mockResolvedValueOnce(answer(409, { error: { code: 'realtime_base_only', message: 'x' } }));
  await expect(placeCall('h')).resolves.toEqual({ ok: false, error: 'Only a harness set up for voice takes calls.', retry: false });
});

test('a refusal is said in words by its status and code; a call this console cannot carry is ended at once', async () => {
  harnessFetch.mockResolvedValueOnce(answer(403, { error: { code: 'realtime_not_enabled', message: 'HR_REALTIME=1' } }));
  await expect(placeCall('h')).resolves.toEqual({ ok: false, error: 'Calls are turned off on this instance.', retry: false });
  harnessFetch.mockResolvedValueOnce(answer(503, { error: { code: 'provider_error', message: 'Azure OpenAI' } }));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, error: expect.not.stringMatching(/azure/i), retry: true });
  harnessFetch.mockRejectedValueOnce(new TypeError('fetch failed'));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, retry: true });
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_w', connect: { ...CONNECT, transport: 'webrtc', url: 'https://x' } }));
  harnessFetch.mockResolvedValueOnce(answer(200, { minutes: 0, spend_usd: 0 }));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, retry: false });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/realtime/sessions/sess_w/end', expect.objectContaining({ method: 'POST', keepalive: true }));
  // an answer with no address to connect to is not a call either
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_n' }));
  harnessFetch.mockResolvedValueOnce(answer(200, {}));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, retry: false });
});

test('the device connects only to a wss:// address, or ws:// on its own machine, with its token in the query', () => {
  expect(connectAddress('wss://v.example/v1/realtime/connect', 'a b')).toBe('wss://v.example/v1/realtime/connect?token=a+b');
  expect(connectAddress('ws://127.0.0.1:8790/v1/realtime/connect', 't')).toBe('ws://127.0.0.1:8790/v1/realtime/connect?token=t');
  expect(connectAddress('ws://localhost:8790/v1/realtime/connect', 't')).toBe('ws://localhost:8790/v1/realtime/connect?token=t');
  // a path alone is on this console, whichever way it is served
  const g = globalThis as Record<string, unknown>, had = g.window;
  for (const [origin, to] of [['https://c.example', 'wss://c.example'], ['http://localhost:3000', 'ws://localhost:3000'], ['http://192.168.1.5:3000', null]] as const) {
    g.window = { location: { origin } };
    expect(connectAddress('/v1/realtime/connect', 'a b')).toBe(to && `${to}/api/harness/v1/realtime/connect?token=a+b`);
    expect(connectAddress('//v.example/v1/realtime/connect', 't')).toBeNull();
  }
  g.window = had;
  // plain ws:// anywhere else would carry the token and the audio unencrypted
  expect(connectAddress('ws://v.example/v1/realtime/connect', 't')).toBeNull();
  expect(connectAddress('ws://localhost.v.example/v1/realtime/connect', 't')).toBeNull();
  expect(connectAddress('ws://127.0.0.1.v.example/v1/realtime/connect', 't')).toBeNull();
  expect(connectAddress('ws://10.0.0.5:8790/v1/realtime/connect', 't')).toBeNull();
  expect(connectAddress('https://v.example/x', 't')).toBeNull();
  expect(connectAddress('javascript:alert(1)', 't')).toBeNull();
  expect(connectAddress('not a url', 't')).toBeNull();
});

test('Call is offered only where the bases document says a call is carried over the device protocol', () => {
  expect(voiceCallsOffered({ voiceCalls: { transport: 'websocket' } })).toBe(true);
  expect(voiceCallsOffered({ voiceCalls: { transport: 'webrtc' } })).toBe(false);
  expect(voiceCallsOffered({ voiceCalls: null })).toBe(false);
  expect(voiceCallsOffered({})).toBe(false);
  expect(voiceCallsOffered(null)).toBe(false);
});

test('the task’s events are read as they arrive: a wrapped frame unwrapped, a replayed one and a malformed one left out', async () => {
  const frames = [
    { type: 'realtime.input_transcript.done', transcript: 'Hi' },
    { session_id: 'sess_1', event: { type: 'response.created', response: { id: 'r1' } } },
    { session_id: 'sess_1', replay: true, event: { type: 'response.output_text.delta', delta: 'old' } },
    [1, 2],
  ];
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      const enc = new TextEncoder();
      for (const f of frames) c.enqueue(enc.encode(`data: ${JSON.stringify(f)}\n\n`));
      c.enqueue(enc.encode('data: not json\n\n'));
      c.close();
    },
  });
  harnessFetch.mockResolvedValueOnce({ ok: true, status: 200, body } as unknown as Response);
  const got: string[] = [];
  await readCallEvents('sess 1', (e) => got.push(e.type), new AbortController().signal);
  expect(got).toEqual(['realtime.input_transcript.done', 'response.created']);
  expect(harnessFetch).toHaveBeenCalledWith('/api/harness/v1/sessions/sess%201/events', expect.objectContaining({ cache: 'no-store' }));
  harnessFetch.mockResolvedValueOnce({ ok: false, status: 404, body: null } as unknown as Response);
  await expect(readCallEvents('x', () => {}, new AbortController().signal)).rejects.toThrow('404');
});

// A branch of a voice task, not made yet, is made by its first call: the call names the reply it branches from, never a
// task as well, and a reply that can no longer be branched is said in the words a text branch's refusal uses.
test('a branch’s first call is placed with the reply it branches from, and a call in a task never names one', async () => {
  const w = world({ branchFrom: 'resp_from', model: 'gpt-realtime-2.1' });
  await w.call.start();
  expect(w.placed).toEqual([['chrn_a', null, 'gpt-realtime-2.1', null, 'resp_from']]);
  const open = world({ sessionId: 'sess_open', branchFrom: 'resp_from' });
  await open.call.start();
  expect(open.placed).toEqual([['chrn_a', 'sess_open', null]]);
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_b', connect: CONNECT, model: 'gpt-realtime-2.1' }));
  await expect(placeCall('h', null, 'gpt-realtime-2.1', 'cedar', 'resp_from')).resolves.toMatchObject({ ok: true, sid: 'sess_b' });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"branch_from":"resp_from","model":"gpt-realtime-2.1","voice":"cedar","time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'sess_9', connect: CONNECT }));
  await placeCall('h', 'sess_9', null, null, 'resp_from');
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/harnesses/h/realtime/sessions',
    expect.objectContaining({ body: '{"session_id":"sess_9","time_zone":"Europe/Paris"}' }));
  harnessFetch.mockResolvedValueOnce(answer(409, { error: { code: 'branch_unavailable', message: 'x' } }));
  await expect(placeCall('h', null, null, null, 'resp_gone')).resolves.toEqual({ ok: false, error: BRANCH_REFUSED, retry: false });
});

test('a call on a voice model with no brain model is refused in the service’s words, with Settings as the way on; a call never names a brain', async () => {
  const message = 'Choose a brain model in this agent’s settings before calling on gpt-live-1.2.';
  harnessFetch.mockResolvedValueOnce(answer(422, { error: { code: 'brain_model_required', param: 'brain_model', message } }));
  await expect(placeCall('h', 'sess_9', 'gpt-live-1.2')).resolves.toEqual({ ok: false, error: message, retry: true, fix: 'brain' });
  const sent = JSON.parse(String((harnessFetch.mock.calls[harnessFetch.mock.calls.length - 1][1] as RequestInit).body));
  expect(sent).toEqual({ session_id: 'sess_9', model: 'gpt-live-1.2', time_zone: 'Europe/Paris' });
  expect(JSON.stringify(sent)).not.toMatch(/brain/);
});
