// One call from the console, against stand-ins for the microphone, the audio, the service and the socket: the
// microphone first (a call nobody can speak on is never placed), the call's events to the sheet (never its resume
// token), its audio both ways, and every way it ends closing the socket as a hang-up, metering the call and letting
// go of the microphone.
const harnessFetch = jest.fn();
jest.mock('@/lib/hfetch', () => ({ harnessFetch: (...a: unknown[]) => harnessFetch(...a) }));
jest.mock('@/lib/harness', () => ({ gwHeaders: () => ({ 'content-type': 'application/json' }), basesDoc: jest.fn() }));

import type { CallAudio } from './callAudio';
import type { CallAction } from './callState';
import { LIVE_WAIT_MS, VoiceCall, connectAddress, placeCall, voiceCallsOffered, type CallDeps, type Placed } from './voiceCall';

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

function world(over: Partial<{ placed: Placed; mic: () => Promise<unknown> }> = {}) {
  FakeSocket.all = [];
  const tracks: Track[] = [track()];
  const stream = { getTracks: () => tracks, getAudioTracks: () => tracks } as unknown as MediaStream;
  const audio = { played: 0, cleared: 0, closed: 0, muted: false, onFrame: null as null | ((f: ArrayBuffer) => void) };
  const actions: CallAction[] = [];
  const ended: string[] = [];
  const placed: string[] = [];
  const deps: CallDeps = {
    getUserMedia: jest.fn(() => (over.mic ? over.mic() : Promise.resolve(stream))) as unknown as CallDeps['getUserMedia'],
    startAudio: async (_s, onFrame) => {
      audio.onFrame = onFrame;
      return {
        play: () => { audio.played += 1; }, clear: () => { audio.cleared += 1; },
        setMuted: (m: boolean) => { audio.muted = m; }, close: () => { audio.closed += 1; for (const t of tracks) t.stop(); },
      } as CallAudio;
    },
    placeCall: async (hid) => {
      placed.push(hid);
      return over.placed || { ok: true, sid: 'hrrt_1', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'tok-1', maxMinutes: 10 };
    },
    endCall: (sid) => { ended.push(sid); },
    socket: (url) => new FakeSocket(url) as unknown as WebSocket,
    now: () => 1000,
  };
  const call = new VoiceCall('chrn_a', (a) => actions.push(a), deps);
  calls.push(call);
  return { call, deps, tracks, audio, actions, ended, placed, types: () => actions.map((a) => (a.type === 'event' ? a.event.type : a.type)) };
}

const settle = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };
const calls: VoiceCall[] = [];

afterEach(() => { for (const c of calls.splice(0)) c.dispose(); jest.useRealTimers(); harnessFetch.mockReset(); });

test('the call is placed once the microphone is granted, and connects with its token at the address it named', async () => {
  const w = world();
  await w.call.start();
  expect(w.deps.getUserMedia).toHaveBeenCalledWith({ audio: expect.objectContaining({ channelCount: 1, echoCancellation: true }) });
  expect(w.placed).toEqual(['chrn_a']);
  expect(FakeSocket.all.map((s) => s.url)).toEqual(['wss://voice.example/v1/realtime/connect?token=tok-1']);
  expect(FakeSocket.all[0].binaryType).toBe('arraybuffer');
  expect(w.types()).toEqual(['local.placing', 'local.placed']);
});

test('a microphone that is refused places no call, and says so', async () => {
  const w = world({ mic: () => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' })) });
  await w.call.start();
  expect(w.placed).toEqual([]);
  expect(FakeSocket.all).toHaveLength(0);
  const f = w.actions.find((a) => a.type === 'local.failed');
  expect(f).toMatchObject({ error: expect.stringMatching(/Microphone access is blocked/), retry: true });
});

test('the sheet closed while the browser asked for the microphone: it is let go the moment it is given, and no call is placed', async () => {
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

test('the call’s events reach the sheet, its audio plays and is dropped when cut off, and its resume token stays here', async () => {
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
  expect(w.ended).toEqual(['hrrt_1']);
  expect(w.audio.closed).toBe(1);
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.types().filter((t) => t === 'local.hungup')).toHaveLength(1);
});

test('the sheet going away ends a call in progress the same way, saying nothing more to the sheet', async () => {
  const w = world();
  await w.call.start();
  FakeSocket.all[0].open();
  const n = w.actions.length;
  w.call.dispose();
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(w.ended).toEqual(['hrrt_1']);
  expect(w.tracks[0].stopped).toBe(true);
  expect(w.actions).toHaveLength(n);
});

test('the other side ending the call (1000) is an end the sheet is told of, and the call is metered', async () => {
  const w = world();
  await w.call.start();
  const ws = FakeSocket.all[0];
  ws.open();
  ws.text({ type: 'realtime.session.live' });
  ws.drop(1000);
  expect(w.types().at(-1)).toBe('local.closed');
  expect(w.ended).toEqual(['hrrt_1']);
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
  expect(w.ended).toEqual(['hrrt_1']);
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
  expect(w.ended).toEqual(['hrrt_1']);
  expect(w.tracks[0].stopped).toBe(true);
});

test('a socket that never opens, or opens and never goes live, fails the call in words and ends it', async () => {
  jest.useFakeTimers();
  const a = world();
  await a.call.start();
  FakeSocket.all[0].drop(1006);
  expect(a.actions.at(-1)).toMatchObject({ type: 'local.failed', error: 'The call could not connect. Try again.', retry: true });
  expect(a.ended).toEqual(['hrrt_1']);

  const b = world();
  await b.call.start();
  FakeSocket.all[0].open();
  jest.advanceTimersByTime(LIVE_WAIT_MS);
  expect(b.actions.at(-1)).toMatchObject({ type: 'local.failed', error: 'The call did not connect. Try again.' });
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(b.ended).toEqual(['hrrt_1']);
});

test('a call placed after the sheet closed is ended at once', async () => {
  let answer: (p: Placed) => void = () => {};
  const w = world();
  w.deps.placeCall = () => new Promise((ok) => { answer = ok; });
  const call = new VoiceCall('chrn_a', () => {}, w.deps);
  const started = call.start();
  await settle();
  call.dispose();
  answer({ ok: true, sid: 'hrrt_late', connectUrl: 'wss://v/x', token: 't', maxMinutes: 10 });
  await started;
  expect(w.ended).toEqual(['hrrt_late']);
  expect(FakeSocket.all).toHaveLength(0);
});

// ── the service ──

const answer = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body }) as unknown as Response;

test('placing a call posts to the harness’s call route and reads where to connect', async () => {
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'hrrt_9', client_secret: 'c', transport: 'websocket',
    connect_url: 'wss://voice.example/v1/realtime/connect', max_minutes: 10 }));
  await expect(placeCall('chrn_a b')).resolves.toEqual({ ok: true, sid: 'hrrt_9', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 'c', maxMinutes: 10 });
  expect(harnessFetch).toHaveBeenCalledWith('/api/harness/v1/harnesses/chrn_a%20b/realtime/sessions', expect.objectContaining({ method: 'POST', body: '{}' }));
});

test('a refusal is said in words by its status and code; a call this console cannot carry is ended at once', async () => {
  harnessFetch.mockResolvedValueOnce(answer(403, { error: { code: 'realtime_not_enabled', message: 'HR_REALTIME=1' } }));
  await expect(placeCall('h')).resolves.toEqual({ ok: false, error: 'Calls are turned off on this instance.', retry: false });
  harnessFetch.mockResolvedValueOnce(answer(503, { error: { code: 'provider_error', message: 'Azure OpenAI' } }));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, error: expect.not.stringMatching(/azure/i), retry: true });
  harnessFetch.mockRejectedValueOnce(new TypeError('fetch failed'));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, retry: true });
  harnessFetch.mockResolvedValueOnce(answer(201, { session_id: 'hrrt_w', client_secret: 'c', transport: 'webrtc', connect_url: 'https://x' }));
  harnessFetch.mockResolvedValueOnce(answer(200, { minutes: 0, spend_usd: 0 }));
  await expect(placeCall('h')).resolves.toMatchObject({ ok: false, retry: false });
  expect(harnessFetch).toHaveBeenLastCalledWith('/api/harness/v1/realtime/sessions/hrrt_w/end', expect.objectContaining({ method: 'POST', keepalive: true }));
});

test('the device connects only to a ws:// or wss:// address, with its token in the query', () => {
  expect(connectAddress('wss://v.example/v1/realtime/connect', 'a b')).toBe('wss://v.example/v1/realtime/connect?token=a+b');
  expect(connectAddress('ws://127.0.0.1:8790/v1/realtime/connect', 't')).toBe('ws://127.0.0.1:8790/v1/realtime/connect?token=t');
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
