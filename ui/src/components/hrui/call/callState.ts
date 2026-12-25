// Where a voice call stands, as the call bar shows it (CallBar.tsx, in the composer's place on a Realtime setup's
// task): idle (Start call), the microphone, calling, connecting, live, reconnecting, ended or failed, whether the
// microphone is muted, how long it has been live, and why it ended or failed, in the caller's words. One reducer over
// the call's own events and the page's, pure, so every event's effect is tested (callState.test.ts).
//
// What was said is not here: the call's turns are the task's conversation, drawn as a text task's are
// (lib/conversation callFeed, from the session's live events). This is only the call itself, and the question the
// call has put on the caller's screen (UEP #944), while it stands.
import { branchRefused, type InputQuestion, type InputRequest } from '@/lib/conversation';

export type Phase = 'idle' | 'mic' | 'placing' | 'connecting' | 'live' | 'reconnecting' | 'ended' | 'failed';

/** Why a call ended (endWords). */
export type Ending = 'you' | 'limit' | 'lost' | 'dropped' | 'error' | 'other';

export interface CallState {
  phase: Phase;
  muted: boolean;
  /** the task the call is held in, once placing it answered */
  sid: string | null;
  /** when the call went live and when it ended (ms), for its length */
  liveAt: number | null;
  endedAt: number | null;
  /** the longest the call may last, as placing it answered (null when it did not say) */
  maxMinutes: number | null;
  /** the realtime model the call runs on, as placing it answered (null until then, or when it did not say) */
  model: string | null;
  /** the voice the call speaks in, as placing it answered (absent until then, or when it did not say) */
  voice?: string;
  ending: Ending | null;
  /** the call said it failed (an `error` event): a close that follows is an error, not a plain end */
  fault: boolean;
  /** what went wrong, in words, when the call failed */
  error: string | null;
  /** whether calling again can help */
  retry: boolean;
  /** what the person can do about a failure besides calling again: 'brain', choose the setup's brain model in its
   *  Settings (a GPT-Live voice model has none). Absent for every other failure. */
  fix?: 'brain';
  /** the question the call has put on the caller's screen, while it stands (none between calls) */
  ask: CallAsk | null;
}

/** A question during a call (realtime.input_request): the same item a task's question is, drawn by the same card. */
export interface CallAsk {
  request: InputRequest;
  /** open: waiting for the caller; sending: their answer is on its way; answered: the call took it */
  state: 'open' | 'sending' | 'answered';
  /** the answer in words, as the card summed it up when the caller tapped it ('' when it was not tapped here) */
  shown: string;
  /** the call's words for an answer that did not fit, and the field it named: the question still stands */
  refused: { message: string; param: string } | null;
}

export type ServerEvent = { type: string } & Record<string, unknown>;

export type CallAction =
  | { type: 'local.reset' }
  | { type: 'local.start' }
  | { type: 'local.placing' }
  | { type: 'local.placed'; sid: string; maxMinutes: number; model?: string; voice?: string }
  | { type: 'local.heard'; at: number }
  | { type: 'local.reconnecting' }
  | { type: 'local.muted'; muted: boolean }
  | { type: 'local.hungup'; at: number }
  | { type: 'local.lost'; at: number }
  | { type: 'local.closed'; at: number }
  | { type: 'local.failed'; error: string; retry: boolean; fix?: 'brain'; at: number }
  /** the caller tapped an answer to the question `id`, and it went out on the call */
  | { type: 'local.asked'; id: string; shown: string }
  /** the answered question `id` has been shown long enough: it closes */
  | { type: 'local.ask_closed'; id: string }
  | { type: 'event'; event: ServerEvent; at: number };

export function initialCall(): CallState {
  return { phase: 'idle', muted: false, sid: null, liveAt: null, endedAt: null, maxMinutes: null, model: null, ending: null,
    fault: false, error: null, retry: false, ask: null };
}

const optionsOf = (v: unknown) => (Array.isArray(v)
  ? v.filter((o) => o && typeof o === 'object' && typeof (o as { label?: unknown }).label === 'string').map((o) => {
    const { id, label, description } = o as { id?: unknown; label: string; description?: unknown };
    // an option the call names by its label alone is answered by its label
    return { id: typeof id === 'string' && id ? id : label, label, ...(typeof description === 'string' ? { description } : {}) };
  })
  : undefined);

/** One question of the item as the card reads it: options with an id each, and the caller's own words allowed only
 *  where the item says `allow_other: true`. */
function questionOf<Q extends InputQuestion>(q: Q): Q {
  const options = optionsOf(q.options);
  return { ...q, prompt: typeof q.prompt === 'string' ? q.prompt : '', allow_other: q.allow_other === true,
    ...(options ? { options } : {}) };
}

/** The question a realtime.input_request carries, or null when its item is not one (no id, no kind). */
export function callAskOf(item: unknown): InputRequest | null {
  if (!item || typeof item !== 'object') return null;
  const r = item as InputRequest;
  if (typeof r.id !== 'string' || !r.id || typeof r.kind !== 'string') return null;
  const questions = Array.isArray(r.questions)
    ? r.questions.filter((q) => q && typeof q === 'object').map((q, i) => questionOf({ ...q, id: typeof q.id === 'string' && q.id ? q.id : `q${i + 1}` }))
    : undefined;
  return { ...questionOf(r), ...(questions ? { questions } : {}) };
}

/** The question `id` names, when it is the one on the screen. */
const askIs = (s: CallState, id: unknown) => !!s.ask && typeof id === 'string' && s.ask.request.id === id;

/** A call is on from the microphone's question until it ends or fails. */
export const inCall = (s: Pick<CallState, 'phase'>) =>
  s.phase === 'mic' || s.phase === 'placing' || s.phase === 'connecting' || s.phase === 'live' || s.phase === 'reconnecting';

const over = (s: CallState) => s.phase === 'ended' || s.phase === 'failed' || s.phase === 'idle';
const str = (v: unknown) => (typeof v === 'string' ? v : '');

/** Anything the call says or plays shows it is live, should its live event not have come first. */
function heard(s: CallState, at: number): CallState {
  if (s.phase !== 'connecting' && s.phase !== 'reconnecting') return s;
  return { ...s, phase: 'live', liveAt: s.liveAt ?? at };
}

function ended(s: CallState, ending: Ending, at: number): CallState {
  if (over(s)) return s;
  // a question still on the screen goes with the call
  return { ...s, phase: 'ended', ending, endedAt: at, retry: ending !== 'you', ask: null };
}

/** The call's reason for an end, as an Ending. A hang-up the caller did not make was made on the other side. */
export function endingOf(reason: string): Ending {
  switch (reason) {
    case 'budget': case 'max_minutes': case 'max_cost_usd': return 'limit';
    case 'device_lost': return 'lost';
    case 'provider_closed': case 'provider_lost': return 'dropped';
    case 'error': case 'brain_refused': return 'error';
    default: return 'other';
  }
}

// a close the caller did not ask for, with no reason said, at the call's own limit, is the limit (5 s of margin:
// the call's clock starts a moment before it is live here)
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
    // a question on the caller's screen: one at a time, a new one in the place of any before it
    case 'realtime.input_request': {
      const request = over(s) ? null : callAskOf(e.item);
      return request ? { ...s, ask: { request, state: 'open', shown: '', refused: null } } : s;
    }
    // asked in its place, answered aloud, or let go: it goes away
    case 'realtime.input_request.closed':
      return askIs(s, e.input_request_id) ? { ...s, ask: null } : s;
    // the answer was taken: shown as answered, until it closes (local.ask_closed)
    case 'realtime.input_response.done':
      return askIs(s, e.input_request_id) ? { ...s, ask: { ...s.ask!, state: 'answered', refused: null } } : s;
    // the answer did not fit, and the question still stands: the call's words, on the card
    case 'realtime.input_response.refused':
      return askIs(s, e.input_request_id)
        ? { ...s, ask: { ...s.ask!, state: 'open', refused: { message: str(e.message), param: str(e.param) } } }
        : s;
    default:
      return s;
  }
}

export function callReducer(s: CallState, a: CallAction): CallState {
  switch (a.type) {
    case 'local.reset': return initialCall();
    // a new call keeps the task it goes on in, and nothing else of the last one
    case 'local.start': return { ...initialCall(), phase: 'mic', sid: s.sid };
    case 'local.placing': return over(s) ? s : { ...s, phase: 'placing' };
    case 'local.placed': return over(s) ? s : { ...s, phase: 'connecting', sid: a.sid, maxMinutes: a.maxMinutes > 0 ? a.maxMinutes : null,
      model: a.model || null, ...(a.voice ? { voice: a.voice } : {}) };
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
      return { ...s, phase: 'failed', error: a.error, retry: a.retry, endedAt: a.at, ask: null, ...(a.fix ? { fix: a.fix } : {}) };
    case 'local.asked':
      return askIs(s, a.id) && s.ask!.state === 'open' ? { ...s, ask: { ...s.ask!, state: 'sending', shown: a.shown, refused: null } } : s;
    case 'local.ask_closed':
      return askIs(s, a.id) && s.ask!.state === 'answered' ? { ...s, ask: null } : s;
    case 'event': return fromEvent(s, a.event, a.at);
    default: return s;
  }
}

/** Why the call ended, in a sentence ('' for a hang-up of the caller's own: nothing needs saying). */
export function endWords(s: Pick<CallState, 'ending' | 'maxMinutes'>): string {
  switch (s.ending) {
    case 'you': return '';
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

/** Where a call that is on stands, in a word or two (the bar's state; a live call's length is beside it). Until it
 *  is live it is Calling…, as a phone says it, from the moment it is placed until the other side answers. */
export function stateWords(s: Pick<CallState, 'phase' | 'muted'>): string {
  switch (s.phase) {
    case 'mic': return 'Waiting for your microphone…';
    case 'placing': return 'Calling…';
    case 'connecting': return 'Calling…';
    case 'reconnecting': return 'Reconnecting…';
    case 'live': return s.muted ? 'Muted' : 'Live';
    default: return '';
  }
}

// ── what went wrong, in words ─────────────────────────────────────────────────────────────────────

export const NETWORK = 'The call could not be placed. Check your connection, then try again.';
export const NOT_FROM_HERE = 'Calls on this instance cannot be placed from here.';
export const MIC_INSECURE = 'Your browser lets this page use the microphone only over a secure (https) address.';
export const AUDIO_FAILED = 'Your browser could not start the call’s audio.';
export const NO_CONNECT = 'The call could not connect. Try again.';
export const NO_LIVE = 'The call did not connect. Try again.';

export const NEEDS_BRAIN = 'This voice model needs a brain model to think with. Choose one in Settings, then call again.';
// words that name how the service is built: a refusal carrying one is not shown as it is (settingsModel plain)
const INTERNAL = /\b(blob|vault|graph|gremlin|cosmos|tenant|azure|postgres|spanner|vertex|gateway|runner|relay|sandbox|container)\b/i;

/** Placing the call was refused: what to say, whether calling again can help, and what else can (`fix`). `message` is
 *  the service's own words, said where they are the clearest: a voice model with no brain model, which only Settings
 *  can give it. */
export function placeError(status: number, code: string, message = ''): { error: string; retry: boolean; fix?: 'brain' } {
  if (status === 409 && code === 'realtime_base_only') return { error: 'Only a harness set up for voice takes calls.', retry: false };
  // a GPT-Live voice model only speaks and listens: with no brain model to think with, its call is refused until one is
  // chosen in the setup's Settings (the bar links there); another model in the picker beside it may be called now
  if (status === 422 && code === 'brain_model_required') {
    const m = message.trim();
    const said = m && m.length <= 240 && !INTERNAL.test(m) ? (/[.!?]$/.test(m) ? m : `${m}.`) : NEEDS_BRAIN;
    return { error: said, retry: true, fix: 'brain' };
  }
  // the model chosen for the call is not one this instance can call on now: another model in the picker beside it may be
  if (status === 422 && code === 'model_unavailable') {
    return { error: 'This model can’t take calls right now. Choose another model, then try again.', retry: true };
  }
  // the voice chosen is not one of the model's (another model was chosen since): the picker beside it lists the model's
  if (status === 422 && code === 'voice_unavailable') {
    return { error: 'This model doesn’t have that voice. Choose another voice, then try again.', retry: true };
  }
  // the reply a new task was to be branched from can no longer be (deleted since, or its files not kept)
  if (status === 409 && code === 'branch_unavailable') return { error: branchRefused(message), retry: false };
  if (status === 409 && code === 'session_busy') {
    return { error: 'This task is busy: a call or a task is already running in it. Try again once it ends.', retry: true };
  }
  if (status === 503 && code === 'realtime_needs_harness') return { error: 'This instance cannot place calls.', retry: false };
  if (status === 403) return { error: 'Calls are turned off on this instance.', retry: false };
  if (status === 404) return { error: 'This task or harness is no longer in this workspace.', retry: false };
  if (status === 401) return { error: 'You are signed out. Sign in, then try again.', retry: false };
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
    return { error: 'Microphone access is blocked. Allow it for this site in your browser, then try again.', retry: true };
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError' || name === 'DevicesNotFoundError') {
    return { error: 'No microphone was found. Connect one, then try again.', retry: true };
  }
  if (name === 'NotReadableError' || name === 'TrackStartError' || name === 'AbortError') {
    return { error: 'Your microphone is in use by another app. Close it, then try again.', retry: true };
  }
  return { error: 'The microphone could not be opened. Try again.', retry: true };
}
