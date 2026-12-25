// One voice call from the console, start to end (the call bar draws it: CallBar.tsx, useVoiceCall; callState.ts says
// where it stands). A call is held in a task of a Realtime setup, the way a text task's turns are:
//
//   1. the microphone, first: a call nobody can speak on is never placed (and so never metered)
//   2. POST /v1/harnesses/{id}/realtime/sessions {session_id?, branch_from?, model?, voice?, time_zone?, languages?}:
//      the call, in a new task, or in the open task when it names one, or in a new task branched from a reply (a branch not made
//      yet: the call makes it, and starts from what was said up to the reply), on the realtime model the person chose for it (none: the setup's own), in
//      the voice they chose of that model's (none: the setup's own where the model has it, else the model's default),
//      told the date and time in the browser's time zone, with the browser's languages as a hint for the transcript of
//      what the caller says. The answer names the task (`session_id`), the call's `model`
//      and `voice`, and where the device connects
//      (`connect: {transport: "websocket", url, token, expires_at}`), with a token good for a short time
//   3. GET /v1/sessions/{sid}/events, the task's live events: the call from its first event (each numbered,
//      `sequence_number`), the caller's words as each is transcribed, and each of the model's turns as the same events
//      a text turn streams (lib/conversation callFeed draws them as the conversation)
//   4. a WebSocket at connect.url?token=…: PCM16 mono 24 kHz both ways as binary messages (callAudio.ts), mute and
//      unmute as JSON text. A first text message may be a resume token, kept here and never shown or stored
//   5. hanging up: realtime.session.end, the socket closed with 1000 (any other close pauses the call), and
//      POST /v1/realtime/sessions/{sid}/end, which meters it. Leaving the task or the page and a call that fails
//      once placed all end it the same way, and the microphone is always let go.
//
// During a call the model can put a question on the caller's screen (UEP #944), on the socket as JSON text:
// realtime.input_request {item} (the item a task's question is, drawn by the same card), .closed {input_request_id,
// reason} when it goes (asked again in its place, answered aloud), realtime.input_response.done when an answer was
// taken (shown as answered a moment, then closed) and .refused {code, param, message} when it did not fit (the question
// stands). The caller's tap goes back as realtime.input_response {input_request_id, answer | answers}, the task card's
// own reply. The call's end takes any question with it.
//
// A socket that drops mid-call (anything but 1000) comes back to the same call with its resume token: the call
// waits 20 s for it. Three tries in a row that do not get back (1 s, 2 s, 3 s apart), then the call is over and
// said to be lost. The events feed that drops is read again (1 s, doubling to 8 s) while the call is on: it sends the
// call from its first event again, and what was already drawn (its number is below the next one due) is left out.
import { useEffect, useState } from 'react';
import { harnessFetch } from '@/lib/hfetch';
import { basesDoc, gwHeaders } from '@/lib/harness';
import { readSSEStream } from 'reifyui';
import { readUntilIdle, STREAM_IDLE_MS } from '@/lib/chat';
import type { InputReply } from '@/lib/conversation';
import { startAudio, type CallAudio } from './callAudio';
import {
  AUDIO_FAILED, MIC_INSECURE, NETWORK, NO_CONNECT, NO_LIVE, NOT_FROM_HERE, micError, placeError,
  type CallAction, type ServerEvent,
} from './callState';
import { countAction } from '@/lib/usage-data';

const enc = encodeURIComponent;

/** Whether the bases document says this instance carries a call from the console: over the device protocol this file
 *  speaks (GET /v1/bases `voiceCalls.transport`). */
export function voiceCallsOffered(doc: Record<string, unknown> | null | undefined): boolean {
  const v = doc?.voiceCalls;
  return !!v && typeof v === 'object' && (v as { transport?: unknown }).transport === 'websocket';
}

/** Whether this instance takes calls: null until the bases document is read, false when it says not (or cannot be
 *  read), so a page draws nothing it would take back. */
export function useVoiceCalls(): boolean | null {
  const [on, setOn] = useState<boolean | null>(null);
  useEffect(() => {
    let alive = true;
    basesDoc().then((d) => { if (alive) setOn(voiceCallsOffered(d)); }).catch(() => { if (alive) setOn(false); });
    return () => { alive = false; };
  }, []);
  return on;
}

export type Placed =
  | { ok: true; sid: string; connectUrl: string; token: string; maxMinutes: number; model?: string; voice?: string }
  | { ok: false; error: string; retry: boolean; fix?: 'brain' };

/** What a page opened over plain http on another address than this computer's says of calls, '' elsewhere: a browser gives
 *  such a page no microphone, and Start call would only fail. */
export function noMicHere(): string {
  return typeof window !== 'undefined' && window.isSecureContext === false
    ? 'To make calls, open this page over https. Your browser gives it no microphone here.' : '';
}

/** Plain ws:// is allowed only to the device's own machine (a harness on the same computer); anywhere else the token
 *  and the call's audio would cross the network unencrypted. */
const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1']);

/** Where the device connects, with its token: a wss:// address, or ws:// to localhost / 127.0.0.1 only. A path alone
 *  (what an instance that names no address of its own gives) is on this console, by its API's address, as a share's is. */
export function connectAddress(connectUrl: string, token: string): string | null {
  try {
    const u = connectUrl.startsWith('/v1/') ? new URL(`/api/harness${connectUrl}`, window.location.origin) : new URL(connectUrl);
    if (connectUrl.startsWith('/v1/')) u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:';
    if (u.protocol !== 'wss:' && !(u.protocol === 'ws:' && LOCAL_HOSTS.has(u.hostname))) return null;
    u.searchParams.set('token', token);
    return u.toString();
  } catch { return null; }
}

const str = (v: unknown) => (typeof v === 'string' ? v : '');
const obj = (v: unknown) => (v && typeof v === 'object' ? v as Record<string, unknown> : null);

/** The caller's IANA time zone as the browser says it ("America/Los_Angeles"), '' where it says none: the call is
 *  told the date and time there (the service takes one it does not know as UTC). */
export function callerTimeZone(): string {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch { return ''; }
}

// a language code as the service takes one (BCP-47: two or three letters, then subtags of two to eight)
const LANGUAGE = /^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$/;
/** How many languages a call takes (the voice service refuses more, in words). */
export const CALLER_LANGUAGES_MAX = 32;

/** The languages the caller speaks, as the browser lists them (its languages, most preferred first; else its one
 *  language): trimmed, each once, up to the service's 32 (CALLER_LANGUAGES_MAX), and only codes the service takes, so a
 *  call is never refused for how a browser writes one or how many it lists. [] where it lists none. A hint for the transcript of what the caller says, as the time
 *  zone is for the date: nothing a person sets. */
export function callerLanguages(): string[] {
  try {
    const nav = typeof navigator === 'undefined' ? undefined : navigator;
    const listed: readonly string[] = nav?.languages?.length ? nav.languages : [nav?.language || ''];
    const out: string[] = [];
    for (const l of listed) {
      const code = String(l || '').trim();
      if (code && LANGUAGE.test(code) && !out.includes(code)) out.push(code);
    }
    return out.slice(0, CALLER_LANGUAGES_MAX);
  } catch { return []; }
}

/** Places a call on a harness, with this instance's defaults: in a new task, or in `sessionId`'s, or in a new task
 *  branched from the reply `branchFrom`; on `model`, or on the setup's own model when none is named; in `voice`, one of
 *  that model's, or the setup's own for the model (else the model's default) when none is named; told the date and
 *  time in the caller's time zone, with the caller's languages as a hint for the transcript of what they say. */
export async function placeCall(harnessId: string, sessionId?: string | null, model?: string | null, voice?: string | null,
  branchFrom?: string | null): Promise<Placed> {
  const tz = callerTimeZone();
  const langs = callerLanguages();
  let r: Response;
  try {
    r = await harnessFetch(`/api/harness/v1/harnesses/${enc(harnessId)}/realtime/sessions`,
      { method: 'POST', headers: gwHeaders(),
        body: JSON.stringify({ ...(sessionId ? { session_id: sessionId } : {}), ...(branchFrom && !sessionId ? { branch_from: branchFrom } : {}),
          ...(model ? { model } : {}), ...(voice ? { voice } : {}),
          ...(tz ? { time_zone: tz } : {}), ...(langs.length ? { languages: langs } : {}) }) });
  } catch { return { ok: false, error: NETWORK, retry: true }; }
  let d: Record<string, unknown> | null = null;
  try { d = await r.json() as Record<string, unknown> | null; } catch { /* the status says enough */ }
  if (!r.ok) {
    const err = obj(d?.error);
    return { ok: false, ...placeError(r.status, str(err?.code), str(err?.message)) };
  }
  const sid = str(d?.session_id);
  const c = obj(d?.connect);
  const connectUrl = str(c?.url);
  const token = str(c?.token);
  if (c?.transport !== 'websocket' || !sid || !token || !connectAddress(connectUrl, token)) {
    // a call this console cannot carry: it is ended at once, so nothing is left open
    if (sid) endCall(sid);
    return { ok: false, error: NOT_FROM_HERE, retry: false };
  }
  countAction('start_voice_call');
  const on = str(d?.model), says = str(d?.voice);
  return { ok: true, sid, connectUrl, token, maxMinutes: Number(d?.max_minutes) || 0, ...(on ? { model: on } : {}), ...(says ? { voice: says } : {}) };
}

/** Ends and meters a call. Sent so that it outlives the page (keepalive), and answered by nobody: asked again,
 *  the route answers the same figures and meters nothing more. */
export function endCall(sid: string): void {
  void harnessFetch(`/api/harness/v1/realtime/sessions/${enc(sid)}/end`,
    { method: 'POST', headers: gwHeaders(), body: '{}', keepalive: true }).catch(() => {});
}

/** One read of a call's task's live events, each to `onEvent` as it arrives, until the feed ends, goes quiet past
 *  STREAM_IDLE_MS, or `signal` ends it. Each frame is one event; a frame wrapped as the setup's own feed wraps them
 *  ({event}) is unwrapped, and one that feed marks as history (`replay`) left out. Throws when the feed cannot be
 *  opened. */
export async function readCallEvents(sid: string, onEvent: (ev: ServerEvent) => void, signal: AbortSignal): Promise<void> {
  const res = await harnessFetch(`/api/harness/v1/sessions/${enc(sid)}/events`, { headers: gwHeaders(), cache: 'no-store', signal });
  if (!res.ok || !res.body) {
    res.body?.cancel().catch(() => { /* nothing to read */ });
    throw new Error(String(res.status));
  }
  await readSSEStream(readUntilIdle(res.body, STREAM_IDLE_MS).body as unknown as ReadableStream<Uint8Array>, (data: string) => {
    let v: unknown;
    try { v = JSON.parse(data); } catch { return; }
    const f = obj(v);
    if (!f) return;
    if (f.replay === true) return;
    const e = typeof f.type === 'string' ? f : obj(f.event);
    if (e && typeof e.type === 'string') onEvent(e as ServerEvent);
  });
}

/** How long a connected socket may wait for the call to go live. */
export const LIVE_WAIT_MS = 20_000;
/** How many times a dropped socket comes back to the call, and the wait before each try. */
export const RETRIES = 3;
const RETRY_WAIT_MS = 1000;
/** The longest wait before the events feed is read again. */
export const FEED_WAIT_MAX_MS = 8000;
/** How long a question the call took an answer to stays on the screen, said to be answered, before it closes. */
export const ANSWERED_MS = 1500;
// what may wait in the socket's own buffer before the microphone's frames are dropped (about 10 s of audio): a
// link too slow for the call loses audio, not the page's memory
const MAX_BUFFERED = 240_000;

export interface CallDeps {
  getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>;
  startAudio?: typeof startAudio;
  placeCall?: typeof placeCall;
  endCall?: typeof endCall;
  events?: typeof readCallEvents;
  socket?: (url: string) => WebSocket;
  now?: () => number;
}

export interface CallOpts {
  /** what is saved before the call is placed; it never throws */
  ready?: () => Promise<void>;
  /** the task the call goes on in (a new task when absent) */
  sessionId?: string | null;
  /** with no task: the reply the call's new task is branched from (a branch not made yet) */
  branchFrom?: string | null;
  /** the realtime model the call runs on (the setup's own when absent) */
  model?: string | null;
  /** the voice the call speaks in, one of that model's (the setup's own for the model, else its default, when absent) */
  voice?: string | null;
  /** each of the task's live events that is a turn's (the caller's words, an answer's), for the conversation */
  onTurn?: (ev: ServerEvent) => void;
}

export class VoiceCall {
  private sid = '';
  private connectUrl = '';
  private resume = '';
  private ws: WebSocket | null = null;
  private audio: CallAudio | null = null;
  private done = false;
  private live = false;
  // a dropped socket is being brought back: the first word on the new one says the call is live again
  private back = false;
  private muted = false;
  private tries = 0;
  private liveTimer: ReturnType<typeof setTimeout> | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private feed: AbortController | null = null;
  private feedTimer: ReturnType<typeof setTimeout> | null = null;
  private feedWake: (() => void) | null = null;
  private askTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly d: Required<CallDeps>;
  private readonly ownMic: boolean;

  constructor(private readonly harnessId: string, private readonly dispatch: (a: CallAction) => void, deps: CallDeps = {},
    private readonly opts: CallOpts = {}) {
    this.ownMic = !deps.getUserMedia;
    this.d = {
      getUserMedia: deps.getUserMedia || ((c) => navigator.mediaDevices.getUserMedia(c)),
      startAudio: deps.startAudio || startAudio,
      placeCall: deps.placeCall || placeCall,
      endCall: deps.endCall || endCall,
      events: deps.events || readCallEvents,
      socket: deps.socket || ((url) => new WebSocket(url)),
      now: deps.now || (() => Date.now()),
    };
  }

  /** Whether the call is over (hung up, ended, failed, or let go). */
  get over(): boolean { return this.done; }

  /** The microphone, the call, its events, the connection: each step stops when the call was let go meanwhile. */
  async start(): Promise<void> {
    if (this.done) return;
    // no microphone API at all: the page is not on a secure address (or the browser is too old to call)
    if (this.ownMic && !(typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia)) {
      this.fail(MIC_INSECURE, false);
      return;
    }
    let stream: MediaStream;
    try {
      stream = await this.d.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) {
      if (!this.done) { const m = micError(e); this.fail(m.error, m.retry); }
      return;
    }
    if (this.done) { for (const t of stream.getTracks()) t.stop(); return; }
    try {
      this.audio = await this.d.startAudio(stream, (frame) => this.send(frame));
    } catch {
      for (const t of stream.getTracks()) t.stop();
      if (!this.done) this.fail(AUDIO_FAILED, true);
      return;
    }
    if (this.done) { this.audio.close(); this.audio = null; return; }
    if (typeof window !== 'undefined') window.addEventListener('pagehide', this.onLeave);
    this.dispatch({ type: 'local.placing' });
    await this.opts.ready?.();
    if (this.done) return;
    const branchFrom = this.opts.sessionId ? '' : this.opts.branchFrom || '';
    const placed = branchFrom
      ? await this.d.placeCall(this.harnessId, null, this.opts.model || null, this.opts.voice || null, branchFrom)
      : this.opts.voice
        ? await this.d.placeCall(this.harnessId, this.opts.sessionId || null, this.opts.model || null, this.opts.voice)
        : await this.d.placeCall(this.harnessId, this.opts.sessionId || null, this.opts.model || null);
    if (this.done) { if (placed.ok) this.d.endCall(placed.sid); return; }
    if (!placed.ok) { this.fail(placed.error, placed.retry, placed.fix); return; }
    this.sid = placed.sid;
    this.connectUrl = placed.connectUrl;
    this.dispatch({ type: 'local.placed', sid: placed.sid, maxMinutes: placed.maxMinutes, ...(placed.model ? { model: placed.model } : {}),
      ...(placed.voice ? { voice: placed.voice } : {}) });
    // the task's events first, so nothing said once the call connects is missed
    void this.listen();
    this.connect(placed.token);
  }

  /** The caller hung up. */
  hangUp(): void {
    if (this.done) return;
    this.dispatch({ type: 'local.hungup', at: this.d.now() });
    this.finish();
  }

  /** The bar is gone (the task was left): the call ends with it, and says nothing more. */
  dispose(): void {
    if (!this.done) this.finish();
  }

  setMuted(muted: boolean): void {
    if (this.done) return;
    this.muted = muted;
    this.audio?.setMuted(muted);
    this.say({ type: muted ? 'realtime.input.mute' : 'realtime.input.unmute' });
    this.dispatch({ type: 'local.muted', muted });
  }

  /** Words the caller typed while the call is live: sent on the call (realtime.input.text), answered aloud as their
   *  speech is; the call's stream then carries them as the caller's message. False when there is no live call to
   *  take them (nothing is sent). */
  typeText(text: string): boolean {
    const t = text.trim();
    if (!t || this.done || !this.ws || this.ws.readyState !== 1 || this.back) return false;
    this.say({ type: 'realtime.input.text', text: t } as { type: string });
    return true;
  }

  /** The caller's answer to the question `id` on their screen, as the card made it (`{answer}`, or `{answers}` for a
   *  form; null or left out = skipped), sent on the call (realtime.input_response); `shown` is the answer in words, for
   *  the card's answered state. False when there is no live call to take it (nothing is sent). */
  answer(id: string, reply: InputReply, shown: string): boolean {
    if (!id || this.done || !this.ws || this.ws.readyState !== 1 || this.back) return false;
    this.say({ type: 'realtime.input_response', input_request_id: id, ...reply });
    this.dispatch({ type: 'local.asked', id, shown });
    return true;
  }

  /** How loud the microphone is now, 0 to 1 (nothing while muted or before the audio runs). */
  level(): number {
    return this.done || this.muted || !this.audio ? 0 : this.audio.level();
  }

  // ── inside ──
  private onLeave = () => { this.finish(); };

  // A connection the call took back sends nothing until its new resume token has arrived on it: the call spends the
  // token it was opened with at the device's first message, so a frame sent before would spend it with no way back.
  private say(event: { type: string; [k: string]: unknown }): void {
    const ws = this.ws;
    if (this.back) return;
    if (ws && ws.readyState === 1) { try { ws.send(JSON.stringify(event)); } catch { /* closing */ } }
  }

  private send(frame: ArrayBuffer): void {
    const ws = this.ws;
    if (this.muted || this.back || !ws || ws.readyState !== 1 || ws.bufferedAmount > MAX_BUFFERED) return;
    try { ws.send(frame); } catch { /* closing */ }
  }

  /** The task's live events, read again after a drop while the call is on. Each read sends the call from its first
   *  event, numbered from 0: an event already handed on (below `next`) is not handed on again. */
  private async listen(): Promise<void> {
    let tries = 0, next = 0;
    while (!this.done) {
      const c = new AbortController();
      this.feed = c;
      let heard = false;
      try {
        await this.d.events(this.sid, (ev) => {
          // "no call live" is the feed answering before this call was taken in, never this call's end: read it again
          if (ev.type === 'realtime.session.ended' && ev.reason === 'no_call') { c.abort(); return; }
          heard = true;
          const n = ev.sequence_number;
          if (typeof n === 'number') { if (n < next) return; next = n + 1; }
          this.fromFeed(ev);
        }, c.signal);
      } catch { /* not opened, or dropped: read again below */ }
      if (this.done) return;
      tries = heard ? 1 : tries + 1;
      const wait = Math.min(FEED_WAIT_MAX_MS, 1000 * 2 ** (tries - 1));
      await new Promise<void>((r) => {
        this.feedWake = () => { this.feedWake = null; r(); };
        this.feedTimer = setTimeout(() => { this.feedTimer = null; this.feedWake?.(); }, wait);
      });
    }
  }

  private fromFeed(ev: ServerEvent): void {
    if (this.done) return;
    if (ev.type.startsWith('realtime.session.')) {
      this.dispatch({ type: 'event', event: ev, at: this.d.now() });
      if (ev.type === 'realtime.session.ended') this.finish();
      return;
    }
    // an error is the call's (the bar says it failed if it ends now) and the turn's being said, if one is
    if (ev.type === 'error') this.dispatch({ type: 'event', event: ev, at: this.d.now() });
    try { this.opts.onTurn?.(ev); } catch { /* a drawing never ends the call */ }
  }

  private connect(token: string): void {
    const url = connectAddress(this.connectUrl, token);
    let ws: WebSocket;
    try {
      if (!url) throw new Error('no address');
      ws = this.d.socket(url);
    } catch {
      this.dropped(false);
      return;
    }
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    let opened = false;
    ws.onopen = () => {
      if (this.ws !== ws) return;
      opened = true;
      if (this.muted) this.say({ type: 'realtime.input.mute' });
      if (!this.live) {
        this.liveTimer = setTimeout(() => { if (!this.live && !this.done) this.fail(NO_LIVE, true); }, LIVE_WAIT_MS);
      }
    };
    ws.onmessage = (m: MessageEvent) => { if (this.ws === ws) this.received(m.data); };
    ws.onclose = (e: CloseEvent) => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (this.done) return;
      if (e.code === 1000) {
        // the other side ended the call
        this.dispatch({ type: 'local.closed', at: this.d.now() });
        this.finish();
        return;
      }
      this.dropped(opened);
    };
  }

  private received(data: unknown): void {
    if (data instanceof ArrayBuffer) {
      this.audio?.play(data);
      this.wentLive();
      return;
    }
    if (typeof data !== 'string') return;
    let e: ServerEvent;
    try {
      const v = JSON.parse(data) as unknown;
      if (!v || typeof v !== 'object' || typeof (v as { type?: unknown }).type !== 'string') return;
      e = v as ServerEvent;
    } catch { return; }
    if (e.type === 'realtime.session.resume_token') {
      // the way back after a drop: kept here alone, never put in what the page draws
      if (typeof e.token === 'string') this.resume = e.token;
      if (this.back) {                       // only a connection the call took back is handed one
        this.wentLive();
        if (this.muted) this.say({ type: 'realtime.input.mute' });   // held until now, like every frame
      }
      return;
    }
    if (e.type === 'realtime.output_audio.cleared') { this.audio?.clear(); return; }
    // anything the call says once it runs shows it is live; a failure or an end before that does not
    if (e.type !== 'error' && e.type !== 'realtime.session.ended' && e.type !== 'realtime.session.paused') this.wentLive();
    // what was said is drawn from the task's events, not from here: only where the call stands is, and the question
    // on the caller's screen (callState: realtime.input_request, .closed, realtime.input_response.done, .refused)
    this.dispatch({ type: 'event', event: e, at: this.d.now() });
    if (e.type === 'realtime.input_response.done' && typeof e.input_request_id === 'string') {
      // answered: said on the card a moment, then it closes (a question asked meanwhile is not this one, and stays)
      const id = e.input_request_id;
      if (this.askTimer) clearTimeout(this.askTimer);
      this.askTimer = setTimeout(() => { this.askTimer = null; if (!this.done) this.dispatch({ type: 'local.ask_closed', id }); }, ANSWERED_MS);
    }
    if (e.type === 'realtime.session.ended') this.finish();
  }

  private wentLive(): void {
    this.tries = 0;                        // a connection the call talks on again: a later drop has its tries anew
    if (this.live && !this.back) return;
    if (this.liveTimer) { clearTimeout(this.liveTimer); this.liveTimer = null; }
    this.live = true;
    this.back = false;
    this.dispatch({ type: 'local.heard', at: this.d.now() });
  }

  /** The socket closed with anything but 1000, or never opened. */
  private dropped(opened: boolean): void {
    if (this.liveTimer) { clearTimeout(this.liveTimer); this.liveTimer = null; }
    if (this.live && this.resume && this.tries < RETRIES) {
      // the same token until a connection hands a new one: a try that never reached the call did not spend it
      this.tries += 1;
      const token = this.resume;
      this.back = true;
      this.dispatch({ type: 'local.reconnecting' });
      this.retryTimer = setTimeout(() => { this.retryTimer = null; if (!this.done) this.connect(token); }, RETRY_WAIT_MS * this.tries);
      return;
    }
    if (this.live) {
      this.dispatch({ type: 'local.lost', at: this.d.now() });
      this.finish();
      return;
    }
    this.fail(opened ? NO_LIVE : NO_CONNECT, true);
  }

  private fail(error: string, retry: boolean, fix?: 'brain'): void {
    if (this.done) return;
    this.dispatch({ type: 'local.failed', error, retry, ...(fix ? { fix } : {}), at: this.d.now() });
    this.finish();
  }

  /** Over, whoever ended it: the call is told, the socket closed as a hang-up, the events feed closed, the
   *  microphone let go, and the call metered. Once. */
  private finish(): void {
    if (this.done) return;
    this.done = true;
    if (this.liveTimer) clearTimeout(this.liveTimer);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.feedTimer) clearTimeout(this.feedTimer);
    if (this.askTimer) clearTimeout(this.askTimer);
    this.liveTimer = this.retryTimer = this.feedTimer = this.askTimer = null;
    this.feed?.abort();
    this.feed = null;
    this.feedWake?.();
    if (typeof window !== 'undefined') window.removeEventListener('pagehide', this.onLeave);
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      if (ws.readyState === 1) { try { ws.send(JSON.stringify({ type: 'realtime.session.end' })); } catch { /* closing */ } }
      try { ws.close(1000); } catch { /* already closed */ }
    }
    this.audio?.close();
    this.audio = null;
    this.resume = '';
    if (this.sid) this.d.endCall(this.sid);
  }
}
