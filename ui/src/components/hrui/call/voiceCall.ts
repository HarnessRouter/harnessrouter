// One voice call from the console, start to end (CallSheet.tsx draws it; callState.ts says what it shows).
//
//   1. the microphone, first: a call nobody can speak on is never placed (and so never metered)
//   2. POST /v1/harnesses/{id}/realtime/sessions: the call, with this instance's defaults (voice, length). The answer
//      names where the device connects (`connect_url`, ws:// or wss://) and a one-time token good for about a minute
//   3. a WebSocket at connect_url?token=…: PCM16 mono 24 kHz both ways as binary messages (callAudio.ts), the call's
//      events as JSON text. The first text message is a resume token, kept here and never shown or stored
//   4. hanging up: realtime.session.end, the socket closed with 1000 (any other close pauses the call), and
//      POST /v1/realtime/sessions/{sid}/end, which meters it. Closing the sheet, leaving the page and a call that
//      fails once placed all end it the same way, and the microphone is always let go.
//
// A socket that drops mid-call (anything but 1000) comes back to the same call with its resume token: the call
// waits 20 s for it. Three tries in a row that do not get back (1 s, 2 s, 3 s apart), then the call is over and
// said to be lost.
import { useEffect, useState } from 'react';
import { harnessFetch } from '@/lib/hfetch';
import { basesDoc, gwHeaders } from '@/lib/harness';
import { startAudio, type CallAudio } from './callAudio';
import {
  AUDIO_FAILED, MIC_INSECURE, NETWORK, NO_CONNECT, NO_LIVE, NOT_FROM_HERE, micError, placeError,
  type CallAction, type ServerEvent,
} from './callState';

const enc = encodeURIComponent;

/** Whether the bases document says a harness here takes a call this console can carry: one a Realtime Harness
 *  relays, whose device protocol this file speaks (GET /v1/bases `voiceCalls.transport`). */
export function voiceCallsOffered(doc: Record<string, unknown> | null | undefined): boolean {
  const v = doc?.voiceCalls;
  return !!v && typeof v === 'object' && (v as { transport?: unknown }).transport === 'websocket';
}

/** Whether to offer Call on a harness (false until the bases document is read, and when it cannot be). */
export function useVoiceCalls(): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    let alive = true;
    basesDoc().then((d) => { if (alive) setOn(voiceCallsOffered(d)); }).catch(() => {});
    return () => { alive = false; };
  }, []);
  return on;
}

export type Placed =
  | { ok: true; sid: string; connectUrl: string; token: string; maxMinutes: number }
  | { ok: false; error: string; retry: boolean };

/** Where the device connects, with its token: a ws:// or wss:// address only. */
export function connectAddress(connectUrl: string, token: string): string | null {
  try {
    const u = new URL(connectUrl);
    if (u.protocol !== 'wss:' && u.protocol !== 'ws:') return null;
    u.searchParams.set('token', token);
    return u.toString();
  } catch { return null; }
}

/** Places a call on a harness, with this instance's defaults. */
export async function placeCall(harnessId: string): Promise<Placed> {
  let r: Response;
  try {
    r = await harnessFetch(`/api/harness/v1/harnesses/${enc(harnessId)}/realtime/sessions`,
      { method: 'POST', headers: gwHeaders(), body: '{}' });
  } catch { return { ok: false, error: NETWORK, retry: true }; }
  let d: Record<string, unknown> | null = null;
  try { d = await r.json() as Record<string, unknown> | null; } catch { /* the status says enough */ }
  if (!r.ok) {
    const err = d && typeof d.error === 'object' && d.error ? d.error as { code?: unknown } : null;
    return { ok: false, ...placeError(r.status, String(err?.code || '')) };
  }
  const sid = typeof d?.session_id === 'string' ? d.session_id : '';
  const connectUrl = typeof d?.connect_url === 'string' ? d.connect_url : '';
  const token = typeof d?.client_secret === 'string' ? d.client_secret : '';
  if (d?.transport !== 'websocket' || !sid || !token || !connectAddress(connectUrl, token)) {
    // a call this console cannot carry: it is ended at once, so nothing is left open
    if (sid) endCall(sid);
    return { ok: false, error: NOT_FROM_HERE, retry: false };
  }
  return { ok: true, sid, connectUrl, token, maxMinutes: Number(d?.max_minutes) || 0 };
}

/** Ends and meters a call. Sent so that it outlives the page (keepalive), and answered by nobody: asked again,
 *  the route answers the same figures and meters nothing more. */
export function endCall(sid: string): void {
  void harnessFetch(`/api/harness/v1/realtime/sessions/${enc(sid)}/end`,
    { method: 'POST', headers: gwHeaders(), body: '{}', keepalive: true }).catch(() => {});
}

/** How long a connected socket may wait for the call to go live. */
export const LIVE_WAIT_MS = 20_000;
/** How many times a dropped socket comes back to the call, and the wait before each try. */
export const RETRIES = 3;
const RETRY_WAIT_MS = 1000;
// what may wait in the socket's own buffer before the microphone's frames are dropped (about 10 s of audio): a
// link too slow for the call loses audio, not the page's memory
const MAX_BUFFERED = 240_000;

export interface CallDeps {
  getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>;
  startAudio?: typeof startAudio;
  placeCall?: typeof placeCall;
  endCall?: typeof endCall;
  socket?: (url: string) => WebSocket;
  now?: () => number;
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
  private readonly d: Required<CallDeps>;
  private readonly ownMic: boolean;

  constructor(private readonly harnessId: string, private readonly dispatch: (a: CallAction) => void, deps: CallDeps = {}) {
    this.ownMic = !deps.getUserMedia;
    this.d = {
      getUserMedia: deps.getUserMedia || ((c) => navigator.mediaDevices.getUserMedia(c)),
      startAudio: deps.startAudio || startAudio,
      placeCall: deps.placeCall || placeCall,
      endCall: deps.endCall || endCall,
      socket: deps.socket || ((url) => new WebSocket(url)),
      now: deps.now || (() => Date.now()),
    };
  }

  /** The microphone, the call, the connection: each step stops when the call was let go meanwhile. */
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
    const placed = await this.d.placeCall(this.harnessId);
    if (this.done) { if (placed.ok) this.d.endCall(placed.sid); return; }
    if (!placed.ok) { this.fail(placed.error, placed.retry); return; }
    this.sid = placed.sid;
    this.connectUrl = placed.connectUrl;
    this.dispatch({ type: 'local.placed', maxMinutes: placed.maxMinutes });
    this.connect(placed.token);
  }

  /** The caller hung up (Hang up, or the sheet closed). */
  hangUp(): void {
    if (this.done) return;
    this.dispatch({ type: 'local.hungup', at: this.d.now() });
    this.finish();
  }

  /** The sheet is gone: the call ends with it, and says nothing more. */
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

  // ── inside ──
  private onLeave = () => { this.finish(); };

  private say(event: { type: string }): void {
    const ws = this.ws;
    if (ws && ws.readyState === 1) { try { ws.send(JSON.stringify(event)); } catch { /* closing */ } }
  }

  private send(frame: ArrayBuffer): void {
    const ws = this.ws;
    if (this.muted || !ws || ws.readyState !== 1 || ws.bufferedAmount > MAX_BUFFERED) return;
    try { ws.send(frame); } catch { /* closing */ }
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
      if (this.back) this.wentLive();        // only a connection the call took back is handed one
      return;
    }
    if (e.type === 'realtime.output_audio.cleared') { this.audio?.clear(); return; }
    // anything the call says once it runs shows it is live; a failure or an end before that does not
    if (e.type !== 'error' && e.type !== 'realtime.session.ended' && e.type !== 'realtime.session.paused') this.wentLive();
    this.dispatch({ type: 'event', event: e, at: this.d.now() });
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

  private fail(error: string, retry: boolean): void {
    if (this.done) return;
    this.dispatch({ type: 'local.failed', error, retry, at: this.d.now() });
    this.finish();
  }

  /** Over, whoever ended it: the call is told, the socket closed as a hang-up, the microphone let go, and the call
   *  metered. Once. */
  private finish(): void {
    if (this.done) return;
    this.done = true;
    if (this.liveTimer) clearTimeout(this.liveTimer);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.liveTimer = this.retryTimer = null;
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
