// What the call sheet shows (CallSheet.tsx), as one reducer over the call's own events and the page's: where the
// call stands (the microphone, calling, connecting, live, reconnecting, ended, failed), what was said, which tools
// ran, and why it ended, in the caller's words. Pure, so every event's effect is tested (callState.test.ts).
//
// The events are the harness's device protocol (RealtimeHarness README, "The API"): realtime.session.live and
// .ended {reason}, realtime.input_transcript.done (the caller's words), realtime.output_transcript.delta and .done
// (the harness's), response.created / .completed / .failed per turn, and response.output_item.added for each tool
// call and its result. Anything else is left alone.

export type Phase = 'mic' | 'placing' | 'connecting' | 'live' | 'reconnecting' | 'ended' | 'failed';

export type Line =
  | { kind: 'you'; key: string; text: string }
  | { kind: 'them'; key: string; rid: string; text: string; done: boolean }
  | { kind: 'tool'; key: string; rid: string; name: string; done: boolean };

/** Why a call ended, as the sheet says it (endWords). */
export type Ending = 'you' | 'limit' | 'lost' | 'dropped' | 'error' | 'other';

export interface CallState {
  phase: Phase;
  lines: Line[];
  muted: boolean;
  /** the turn the harness is answering now, and whether the caller's words it answers are shown yet: the caller's
   *  speech is often transcribed after the answer has begun, and is shown before it */
  open: string | null;
  openHeard: boolean;
  /** when the call went live and when it ended (ms), for its length */
  liveAt: number | null;
  endedAt: number | null;
  /** the longest the call may last, as placing it answered */
  maxMinutes: number | null;
  ending: Ending | null;
  /** the harness said the call failed (an `error` event): a close that follows is an error, not a plain end */
  fault: boolean;
  /** what went wrong, in words, when the call failed */
  error: string | null;
  /** whether calling again can help */
  retry: boolean;
}

export type ServerEvent = { type: string } & Record<string, unknown>;

export type CallAction =
  | { type: 'local.reset' }
  | { type: 'local.placing' }
  | { type: 'local.placed'; maxMinutes: number }
  | { type: 'local.heard'; at: number }
  | { type: 'local.reconnecting' }
  | { type: 'local.muted'; muted: boolean }
  | { type: 'local.hungup'; at: number }
  | { type: 'local.lost'; at: number }
  | { type: 'local.closed'; at: number }
  | { type: 'local.failed'; error: string; retry: boolean; at: number }
  | { type: 'event'; event: ServerEvent; at: number };

export function initialCall(): CallState {
  return { phase: 'mic', lines: [], muted: false, open: null, openHeard: false, liveAt: null, endedAt: null,
    maxMinutes: null, ending: null, fault: false, error: null, retry: false };
}

const over = (s: CallState) => s.phase === 'ended' || s.phase === 'failed';
const str = (v: unknown) => (typeof v === 'string' ? v : '');
const obj = (v: unknown) => (v && typeof v === 'object' ? v as Record<string, unknown> : null);

/** Anything the harness says or plays shows the call is live, should its live event not have come first. */
function heard(s: CallState, at: number): CallState {
  if (s.phase !== 'connecting' && s.phase !== 'reconnecting') return s;
  return { ...s, phase: 'live', liveAt: s.liveAt ?? at };
}

function ended(s: CallState, ending: Ending, at: number): CallState {
  if (over(s)) return s;
  return { ...s, phase: 'ended', ending, endedAt: at, open: null,
    lines: s.lines.map((l) => (l.kind === 'them' && !l.done ? { ...l, done: true } : l)),
    retry: ending !== 'you' };
}

/** The harness's reason for an end, as an Ending. A hang-up the caller did not make was made on the other side. */
export function endingOf(reason: string): Ending {
  switch (reason) {
    case 'budget': return 'limit';
    case 'device_lost': return 'lost';
    case 'provider_closed': return 'dropped';
    case 'error': return 'error';
    default: return 'other';
  }
}

// a close the caller did not ask for, with no reason said, at the call's own limit, is the limit (5 s of margin:
// the harness's clock starts a moment before the call is live here)
const LIMIT_MARGIN_MS = 5000;

function fromEvent(s: CallState, e: ServerEvent, at: number): CallState {
  switch (e.type) {
    case 'realtime.session.live':
    case 'realtime.session.resumed':
      return over(s) ? s : { ...s, phase: 'live', liveAt: s.liveAt ?? at };
    case 'realtime.session.ended':
      return ended(s, endingOf(str(e.reason)), at);
    case 'error':
      return { ...s, fault: true };
    case 'response.created': {
      const r = obj(e.response);
      const rid = str(r?.id);
      if (!rid) return s;
      return { ...s, open: rid, openHeard: Array.isArray(r?.input) && (r?.input as unknown[]).length > 0 };
    }
    case 'response.completed':
    case 'response.failed':
    case 'response.done': {
      const rid = str(obj(e.response)?.id);
      const lines = s.lines.map((l) => (l.kind === 'them' && !l.done && (!rid || l.rid === rid) ? { ...l, done: true } : l));
      return { ...s, lines, open: !rid || s.open === rid ? null : s.open };
    }
    case 'realtime.input_transcript.done': {
      const text = str(e.transcript).trim();
      const t = heard(s, at);
      if (!text) return t;
      const line: Line = { kind: 'you', key: str(e.item_id) || `you${t.lines.length}`, text };
      if (t.lines.some((l) => l.key === line.key)) return t;
      // the answer it starts may already be showing: the caller's words go before it
      if (t.open && !t.openHeard) {
        const first = t.lines.findIndex((l) => l.kind !== 'you' && l.rid === t.open);
        if (first >= 0) return { ...t, openHeard: true, lines: [...t.lines.slice(0, first), line, ...t.lines.slice(first)] };
        return { ...t, openHeard: true, lines: [...t.lines, line] };
      }
      return { ...t, lines: [...t.lines, line] };
    }
    case 'realtime.output_transcript.delta':
    case 'realtime.output_transcript.done': {
      const key = str(e.item_id);
      const t = heard(s, at);
      if (!key) return t;
      const done = e.type === 'realtime.output_transcript.done';
      const i = t.lines.findIndex((l) => l.kind === 'them' && l.key === key);
      if (i < 0) {
        const text = done ? str(e.transcript) : str(e.delta);
        if (!text.trim()) return t;
        return { ...t, lines: [...t.lines, { kind: 'them', key, rid: str(e.response_id), text, done }] };
      }
      const old = t.lines[i] as Extract<Line, { kind: 'them' }>;
      const text = done ? (str(e.transcript) || old.text) : old.text + str(e.delta);
      const lines = t.lines.slice();
      lines[i] = { ...old, text, done: done || old.done };
      return { ...t, lines };
    }
    case 'response.output_item.added': {
      const item = obj(e.item);
      const callId = str(item?.call_id);
      if (!item || !callId) return s;
      const t = heard(s, at);
      if (item.type === 'function_call') {
        if (t.lines.some((l) => l.kind === 'tool' && l.key === callId)) return t;
        return { ...t, lines: [...t.lines, { kind: 'tool', key: callId, rid: str(e.response_id), name: str(item.name), done: false }] };
      }
      if (item.type === 'function_call_output') {
        return { ...t, lines: t.lines.map((l) => (l.kind === 'tool' && l.key === callId ? { ...l, done: true } : l)) };
      }
      return t;
    }
    default:
      return s;
  }
}

export function callReducer(s: CallState, a: CallAction): CallState {
  switch (a.type) {
    case 'local.reset': return initialCall();
    case 'local.placing': return over(s) ? s : { ...s, phase: 'placing' };
    case 'local.placed': return over(s) ? s : { ...s, phase: 'connecting', maxMinutes: a.maxMinutes > 0 ? a.maxMinutes : null };
    case 'local.heard': return heard(s, a.at);
    case 'local.reconnecting': return over(s) ? s : { ...s, phase: 'reconnecting' };
    case 'local.muted': return { ...s, muted: a.muted };
    case 'local.hungup': return ended(s, 'you', a.at);
    case 'local.lost': return ended(s, 'lost', a.at);
    case 'local.closed': {
      // the other side closed the call and said no reason
      const limit = s.liveAt != null && s.maxMinutes != null && a.at - s.liveAt >= s.maxMinutes * 60_000 - LIMIT_MARGIN_MS;
      return ended(s, s.fault ? 'error' : limit ? 'limit' : 'other', a.at);
    }
    case 'local.failed':
      if (over(s)) return s;
      return { ...s, phase: 'failed', error: a.error, retry: a.retry, endedAt: a.at, open: null };
    case 'event': return fromEvent(s, a.event, a.at);
    default: return s;
  }
}

/** Why the call ended, in a sentence. */
export function endWords(s: Pick<CallState, 'ending' | 'maxMinutes'>): string {
  switch (s.ending) {
    case 'you': return 'You hung up.';
    case 'limit': return s.maxMinutes ? `The call reached its ${s.maxMinutes}-minute limit.` : 'The call reached its time limit.';
    case 'lost': return 'The connection was lost.';
    case 'dropped': return 'The call dropped on the other end.';
    case 'error': return 'Something went wrong during the call.';
    default: return 'The call ended.';
  }
}

/** A length of time as m:ss (h:mm:ss past an hour). */
export function clock(ms: number): string {
  const t = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  const ss = String(sec).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** The state line's words. `now` is the clock, for a live call's length. */
export function stateWords(s: CallState, now: number): string {
  switch (s.phase) {
    case 'mic': return 'Allow your microphone to start the call';
    case 'placing': return 'Calling…';
    case 'connecting': return 'Connecting…';
    case 'reconnecting': return 'Reconnecting…';
    case 'live': return `Live · ${clock(now - (s.liveAt ?? now))}${s.muted ? ' · Muted' : ''}`;
    case 'ended': return s.liveAt != null && s.endedAt != null ? `Call ended · ${clock(s.endedAt - s.liveAt)}` : 'Call ended';
    case 'failed': return 'Call failed';
  }
}

/** A tool's name as words: a plug's tool is `<plug>__<tool>`, and both halves read with spaces. */
export function toolWords(name: string): { what: string; where: string } {
  const words = (x: string) => x.replace(/[_-]+/g, ' ').trim();
  const at = name.indexOf('__');
  if (at > 0) return { what: words(name.slice(at + 2)) || words(name), where: words(name.slice(0, at)) };
  return { what: words(name) || 'a tool', where: '' };
}

// ── what went wrong, in words ─────────────────────────────────────────────────────────────────────

export const NETWORK = 'The call could not be placed. Check your connection, then call again.';
export const NOT_FROM_HERE = 'Calls on this instance cannot be placed from here.';
export const MIC_INSECURE = 'Your browser lets this page use the microphone only over a secure (https) address.';
export const AUDIO_FAILED = 'Your browser could not start the call’s audio.';
export const NO_CONNECT = 'The call could not connect. Try again.';
export const NO_LIVE = 'The call did not connect. Try again.';

/** Placing the call was refused: what to say, and whether calling again can help. */
export function placeError(status: number, code: string): { error: string; retry: boolean } {
  if (status === 403) return { error: 'Calls are turned off on this instance.', retry: false };
  if (status === 404) return { error: 'This harness is not in this workspace.', retry: false };
  if (status === 401) return { error: 'You are signed out. Sign in, then call again.', retry: false };
  if (status === 429) return { error: 'Too many calls at once. Try again in a moment.', retry: true };
  if (status === 503 && code === 'provider_error') {
    return { error: 'The call could not start. This instance has no working voice connection.', retry: true };
  }
  if (status === 502) return { error: 'The voice connection did not answer. Try again in a moment.', retry: true };
  if (status >= 500) return { error: 'The call could not be started just now. Try again.', retry: true };
  return { error: 'The call could not be placed.', retry: true };
}

/** The microphone was not given: what to say, and whether calling again can help. */
export function micError(e: unknown): { error: string; retry: boolean } {
  const name = e && typeof e === 'object' && 'name' in e ? String((e as { name: unknown }).name) : '';
  if (name === 'NotAllowedError' || name === 'SecurityError' || name === 'PermissionDeniedError') {
    return { error: 'Microphone access is blocked. Allow it for this site in your browser, then call again.', retry: true };
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError' || name === 'DevicesNotFoundError') {
    return { error: 'No microphone was found. Connect one, then call again.', retry: true };
  }
  if (name === 'NotReadableError' || name === 'TrackStartError' || name === 'AbortError') {
    return { error: 'Your microphone is in use by another app. Close it, then call again.', retry: true };
  }
  return { error: 'The microphone could not be opened. Try again.', retry: true };
}
