'use client';
// The conversation controller: the state machine behind every agent chat surface in the console.
//
// It lives here, NOT in a page, because a conversation outlives the view that shows it: a setup's
// task list, its open task and its trace all read the same one, and a turn keeps streaming while
// another task is open. The pieces below are deliberately MODULE-LEVEL singletons: the conversation
// store, the bus-suppression set, the pending-card list and the turn telemetry. A second copy of any
// of them would give a second view its own store, and the realtime bus would silently stop updating it.
//
// This module owns the turn lifecycle (send, stream, reconcile, stop, settle) and owns NO composer
// state: `send(text, files)` takes what to send as arguments.
import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react';
import { streamResponse, subscribeHarnessEvents, loadSessionTurns, cancelSession,
         type BusMsg, type RespFile, type SessionTurn } from '@/lib/chat';
import { subscribeWorkspaceFeed, type FeedFrame } from '@/lib/workspace-feed';
import { readSettled } from '@/lib/settle';
import { getCurrentWorkspaceRef } from '@/lib/workspace';
import { emitFeedTurn } from '@/lib/feed-turns';
import { track } from '@/lib/analytics';
import { oobById } from '@/lib/harness';
import { fillStep } from '@/lib/tool-steps';
import { withText, withReasoning, withStep, withResult, createConversationStore, createResponsesDispatcher } from 'reifyui';
import { newTurn, reduceTurn, finish, type Turn } from 'reifyui/agent-chat';

// The failure sentence is its own block, marked, and it stays LAST. It reaches a message on two
// paths, the turn's own stream and the settled read of the turns feed, and the second arrival must
// not print it twice (seen as "Error: X Error: X" under a refused turn). And a turn's text and tool
// steps can still arrive after the failed event (the trace chunk that carries them lands after
// the status): appended blindly they glued onto the error line and the feed then wrote the error
// again ("...from the provider20pt", a CheetahClaws turn on OSS, 2026-09-27; the same store here),
// so every append below goes in front of a trailing error block. Ported from OSS ec3c1b3.
const isErrorBlock = (b: Block | undefined): boolean => !!b && b.kind === 'text' && b.error === true;
function beforeError(blocks: Block[], apply: (rest: Block[]) => Block[]): Block[] {
  const last = blocks[blocks.length - 1];
  return isErrorBlock(last) ? [...apply(blocks.slice(0, -1)), last as Block] : apply(blocks);
}
const addText = (blocks: Block[], d: string): Block[] => beforeError(blocks, (r) => withText(r, d));
const addReasoning = (blocks: Block[], d: string): Block[] => beforeError(blocks, (r) => withReasoning(r, d));
const addStep = (blocks: Block[], step: ToolStep): Block[] =>
  fillStep(blocks, step) ?? beforeError(blocks, (r) => withStep(r, step));
const addResult = (blocks: Block[], callId: string, output: string): Block[] => beforeError(blocks, (r) => withResult(r, callId, output));
function errorBlock(blocks: Block[], msg: string): Block {
  return { kind: 'text', text: (blocks.length ? '\n\n' : '') + 'Error: ' + msg, error: true };
}
function withError(blocks: Block[], msg: string): Block[] {
  if (blocks.some((b) => isErrorBlock(b) && b.kind === 'text' && b.text.trimEnd().endsWith('Error: ' + msg))) return blocks;
  return [...blocks, errorBlock(blocks, msg)];
}


/** Turn states the backend considers settled. One definition, used by every settle path. */
export const TERMINAL_TURN = new Set(['done', 'completed', 'failed', 'error', 'cancelled', 'incomplete', 'timeout', 'max_turns']);
/** A record's turn state as a message shows it. A live state (the gateway's _TURN_LIVE: running,
 *  in_progress, queued, starting), or one this console does not know, is running: never drawn as
 *  done, so a read never ends a turn the server has not ended. */
export function turnStatus(status: unknown): AsstMsg['status'] {
  const s = String(status || '');
  if (s === 'failed' || s === 'error') return 'failed';
  if (s === 'cancelled') return 'cancelled';
  if (s === 'incomplete' || s === 'max_turns' || s === 'timeout') return 'incomplete';
  if (s === 'done' || s === 'completed') return 'done';
  return 'running';
}

/** A session card as a task list sees it (mirrors the gateway trace card). */
export interface TraceCard {
  session_id: string; title?: string; status?: string; finished_at?: number;
  model?: string; event_count?: number; elapsed?: number;
}

export interface ChatTarget { name: string; backend: string | null; model?: string; baseId?: string;
  /** The runtime this harness runs on and the model its settings default to (the footer names both). */
  runtime?: string; defaultModel?: string }
/** A branch the server would not make (setup/branch.ts), in a person's words; '' for anything else, which keeps the
 *  server's own sentence. Its reasons speak of checkpoints and responses, and every one of them comes to the same:
 *  this reply can't be branched (an older reply, one whose files weren't kept, one that was deleted). Sending again
 *  won't change that, so it says where to go instead. A 404 is the task it goes on from, out of reach now. */
export const BRANCH_REFUSED = "This reply can't be branched. Branch from another reply, or carry on in the original task.";
/** The one refusal the person can do something about: the server names a folder that is a repository. */
export const BRANCH_OWN_REPOSITORY = "This reply can't be branched: a folder in its files is a Git repository of its own. "
  + 'Branch from a reply before that folder was made.';
export const BRANCH_SOURCE_GONE = "The task this goes on from can't be opened any more, so it can't be branched.";
/** What a reply that can't be branched is said as, from the server's own `message`. */
export function branchRefused(message: string): string {
  return message.includes('a Git repository of its own') ? BRANCH_OWN_REPOSITORY : BRANCH_REFUSED;
}
export function branchRefusal(branchFrom: string | undefined, status: unknown, code: string, message = ''): string {
  if (!branchFrom) return '';
  if (code === 'branch_unavailable') return branchRefused(message);
  if (status === 404) return BRANCH_SOURCE_GONE;
  return '';
}

/** `imported`: part of an earlier turn brought with the task's first request (a recorded run carried
 *  into a task of your own, start/fork.ts; a branch's history), never run in this task. */
export interface UserMsg { role: 'user'; text: string; attachments?: { name: string; dataUri?: string }[]; imported?: true }
export interface ToolStep { name: string; args: string; result?: string; callId?: string;
  /** the tool said this call failed (the record's is_error); absent when it worked */
  isError?: true }
// An assistant turn is an ORDERED list of blocks appended as events arrive, so tool activity is
// interleaved with prose in real time (not all tools hoisted to the top).
export type Block = { kind: 'text'; text: string; error?: true } | { kind: 'tools'; reasoning: string; steps: ToolStep[] };
/** A question's kind (Tasks 3.2, UEP #944): a `form` holds 1..8 questions of the other kinds. A kind this console
 *  does not know is answered in words. */
export type InputKind = 'choice' | 'confirm' | 'free_text' | 'secret' | 'number' | 'form';
export interface InputOption { id: string; label: string; description?: string }
/** One question: a single request's own fields, or one of a form's (each with its own `id`, q1, q2, …). */
export interface InputQuestion {
  kind: InputKind | string;
  /** the question; for a form, its title or a one-line summary */
  prompt: string;
  /** a short name for the question (at most 40 characters) */
  header?: string;
  /** a helper line under the question */
  description?: string;
  options?: InputOption[];
  /** choice only: the answer is one or more option ids */
  multiple?: boolean;
  /** choice only: the person may answer in their own words */
  allow_other?: boolean;
  /** free_text, secret, number */
  placeholder?: string;
  /** number only, each optional */
  min?: number; max?: number; step?: number;
}
export interface InputRequest extends InputQuestion {
  id: string;
  /** a short line above the question(s) */
  title?: string;
  /** form only */
  questions?: (InputQuestion & { id: string })[];
  expires_at?: number;
  /** set here, when an answer was refused: the question had been answered or passed over already, or had expired */
  closed?: 'gone' | 'expired';
}
/** Why the server would not take an answer: the question is no longer open (409) or has expired (410); undefined for
 *  anything else, a task that is busy included. */
export function answerRefusal(input: unknown[] | undefined, status: unknown, code: string): InputRequest['closed'] {
  if ((input?.[0] as { type?: string } | undefined)?.type !== 'input_response') return undefined;
  return status === 410 ? 'expired' : status === 409 && code !== 'session_busy' ? 'gone' : undefined;
}
/** What a question is answered with: an option id or the person's own words (choice, confirm), the text (free_text,
 *  secret), a number, option ids plus at most one own text (a multiple choice), or null: skipped. */
export type InputAnswer = string | number | string[] | null;
/** The answer's part of an input_response: `answer` for a single question, `answers` (by question id) for a form. */
export type InputReply = { answer: InputAnswer } | { answers: Record<string, InputAnswer> };
/** The question at the end of a response, if it ended on one: its last input_request item. */
export function inputRequestOf(response: unknown): InputRequest | undefined {
  const out = (response as { output?: { type?: string }[] } | undefined)?.output;
  if (!Array.isArray(out)) return undefined;
  const item = [...out].reverse().find((x) => x?.type === 'input_request') as unknown as InputRequest | undefined;
  return item && item.id ? item : undefined;
}
/** A question as the gateway also writes it into the turn's last message, for a client that shows only text
 *  (gateway `_input_request_text`, Tasks 3.1): its title, each question, and each choice, with its id as the
 *  response has it and without in the task's own history (`ids` false). The card shows the question here, so the
 *  thread leaves that copy out (questionProseRemoved). */
export function questionProse(ir: InputRequest, ids = true): string {
  const one = (q: InputQuestion, lead = ''): string[] => {
    const lines = [lead + String(q.prompt ?? '')];
    if (q.description) lines.push(String(q.description));
    if (q.kind === 'choice' || q.kind === 'confirm') {
      const opts = q.options && q.options.length ? q.options
        : q.kind === 'confirm' ? [{ id: 'yes', label: 'Yes' }, { id: 'no', label: 'No' }] : [];
      for (const o of opts) lines.push(ids ? `- ${o.label} (${o.id})` : `- ${o.label}`);
    }
    return lines;
  };
  if (ir.kind === 'form') {
    const lines = [String(ir.title || ir.prompt || '')];
    (ir.questions || []).forEach((q, i) => { lines.push(...one(q, `${i + 1}. `)); });
    return lines.filter((x) => x).join('\n');
  }
  return [...(ir.title ? [String(ir.title)] : []), ...one(ir)].join('\n');
}

/** A turn that ended on a question, without the gateway's text copy of that question at the end of its last text
 *  block (a block left empty goes). Only an exact copy is taken out: the agent's own words stay as written. */
export function questionProseRemoved(blocks: Block[], ir: InputRequest | undefined): Block[] {
  if (!ir) return blocks;
  const i = blocks.map((b) => b.kind).lastIndexOf('text');
  const b = i >= 0 ? blocks[i] : undefined;
  if (!b || b.kind !== 'text' || b.error) return blocks;
  const text = b.text.replace(/\s+$/, '');
  const prose = [questionProse(ir).trim(), questionProse(ir, false).trim()].find((x) => x && text.endsWith(x));
  if (!prose) return blocks;
  const kept = text.slice(0, text.length - prose.length).replace(/\s+$/, '');
  return kept ? [...blocks.slice(0, i), { ...b, text: kept }, ...blocks.slice(i + 1)] : [...blocks.slice(0, i), ...blocks.slice(i + 1)];
}

/** The conversation as a person reads it: a question is shown once. The one on the card (`onCard`, its id) leaves the
 *  thread; any other (answered since, expired, or in a task that is read only here) stays there in words, without the
 *  choices' ids. */
export function questionsShown(msgs: Msg[], onCard = ''): Msg[] {
  return msgs.map((m) => {
    if (m.role !== 'assistant' || !m.inputRequest) return m;
    const rest = questionProseRemoved(m.blocks, m.inputRequest);
    if (rest === m.blocks) return m;
    return { ...m, blocks: m.inputRequest.id === onCard ? rest : addText(rest, `${rest[rest.length - 1]?.kind === 'text' ? '\n\n' : ''}${questionProse(m.inputRequest, false)}`) };
  });
}

export interface AsstMsg { role: 'assistant'; blocks: Block[]; files: RespFile[]; status: 'running' | 'done' | 'failed' | 'cancelled' | 'incomplete';
  /** Why an incomplete turn is incomplete (max_steps | timeout | interrupted) — from the
   *  gateway's incomplete_details. Absent on records from before the field existed, which is
   *  why the badge itself must not assert a cause. */
  incompleteReason?: string;
  /** The question a turn ended on (Tasks 3.2), while it is still the person's to answer. */
  inputRequest?: InputRequest;
  /** the server's own sentence for a refusal, when it sent one (shown beside the reason) */
  incompleteDetail?: string;
  /** Seconds this turn took, when the gateway kept it. */
  elapsed?: number;
  /** Whole seconds from when its record says it began to when it ended (turnSpan), for a finished turn read from
   *  its record; absent where the record doesn't say both. */
  span?: number;
  /** an earlier turn brought with the task's first request (see UserMsg) */
  imported?: true;
  /** The turn's clock: the same events folded by reifyui's reduceTurn as they arrived, so a view can
   *  say when each call started and answered. Only a turn this browser watched live has one; a turn
   *  read from the record has none and shows no durations, never guessed ones. */
  clock?: Turn }
// AGENTS.md / CLAUDE.md are harness-internal instruction files the runner seeds into the workspace
// (they surface installed skills to the agent). They are never user-facing outputs, so they must
// never render as output file cards, including on older sessions that captured them before the
// gateway started excluding them.
const _INTERNAL_OUT = new Set(['AGENTS.md', 'CLAUDE.md', 'QWEN.md', 'GEMINI.md']);
export const isInternalOutput = (name?: string) =>
  !!name && (_INTERNAL_OUT.has(name) || name.startsWith('.harness/') || name.includes('/.harness/'));
export type Msg = UserMsg | AsstMsg;

/** The server's turns, plus a local tail the server never recorded: a follow-up that was refused
 *  or never started keeps its bubble and its state instead of being reconciled away. */
export function keepUnrecordedTail(server: Msg[], local: Msg[]): Msg[] {
  const users = (ms: Msg[]) => ms.filter((m) => m.role === 'user').length;
  const n = users(server);
  if (users(local) <= n) return server;
  let seen = 0, cut = local.length;
  for (let i = 0; i < local.length; i++) { if (local[i].role === 'user') { seen++; if (seen > n) { cut = i; break; } } }
  const tail = local.slice(cut);
  const lastA = [...tail].reverse().find((x) => x.role === 'assistant') as AsstMsg | undefined;
  if (!lastA || lastA.status === 'running') return server;   // a live turn the server has not written yet: the caller decides
  return [...server, ...tail];
}

/** The record's messages, keeping the clocks the live ones had (matched answer by answer): a turn
 *  settled from its record after its stream dropped keeps the times it was seen working. */
export function carryClocks(server: Msg[], local: Msg[]): Msg[] {
  const clocks = local.filter((x): x is AsstMsg => x.role === 'assistant').map((a) => a.clock);
  let i = 0;
  return server.map((x) => {
    if (x.role !== 'assistant') return x;
    const c = clocks[i++];
    return c ? { ...x, clock: c } : x;
  });
}

/** How long a finished turn took, as its record says: its end less its start, both whole Unix seconds; undefined where
 *  the record doesn't say both (a running turn has no end), or says them out of order. */
export function turnSpan(t: Pick<SessionTurn, 'created_at' | 'completed_at'>): number | undefined {
  const a = t.created_at, b = t.completed_at;
  return typeof a === 'number' && typeof b === 'number' && Number.isFinite(a) && Number.isFinite(b) && a > 0 && b >= a
    ? Math.round(b - a) : undefined;
}

export function msgsFromTurns(turns: SessionTurn[]): { msgs: Msg[]; running: boolean } {
  const m: Msg[] = [];
  let running = false;
  for (const t of turns) {
    const imported = t.imported ? { imported: true as const } : {};
    if (t.user || (t.user_files || []).length) {
      m.push({ role: 'user', text: t.user,
        attachments: (t.user_files || []).map((f) => ({ name: f.name })), ...imported });
    }
    // the gateway's turns name a tool's result `output` (its first 4,000 characters); `result` is the older name
    const steps: ToolStep[] = (t.tools || []).map((x) => ({ name: x.name, args: x.arguments, result: x.result ?? x.output,
      ...(x.is_error ? { isError: true as const } : {}) }));
    const blocks: Block[] = [];
    if (steps.length) blocks.push({ kind: 'tools', reasoning: '', steps });
    if (t.assistant) blocks.push({ kind: 'text', text: t.assistant });
    // a failed turn's reason, the line the live stream appended as its error event
    const why = (t as { error?: string }).error;
    if (why && (t.status === 'failed' || t.status === 'error')) blocks.push(errorBlock(blocks, why));
    const st = turnStatus(t.status);
    if (st === 'running') running = true;
    m.push({ role: 'assistant', blocks, files: t.files || [], status: st,
      incompleteReason: (t as { incomplete_reason?: string }).incomplete_reason || undefined,
      incompleteDetail: (t as { incomplete_detail?: string }).incomplete_detail || undefined,
      inputRequest: (t as { input_request?: InputRequest }).input_request || undefined,
      elapsed: typeof t.elapsed === 'number' ? t.elapsed : undefined,
      ...(st !== 'running' && turnSpan(t) !== undefined ? { span: turnSpan(t) } : {}), ...imported });
  }
  return { msgs: m, running };
}

// Optimistic Recents entries: a just-sent NEW task shows in the list INSTANTLY. The durable card
// only lands after session allocation + the first trace write (seconds on a cold start), so without
// this the list lags every new send. An entry drops the moment the server list contains its session
// (sid learned from response.created), or after a safety expiry if the send failed before a session
// existed. Module-level (like _runningSids) so it survives panel re-renders.
export type PendingCard = { tempId: string; harness: string; title: string; at: number; sid?: string };
let _pendingCards: PendingCard[] = [];
export function addPendingCard(harness: string, title: string): string {
  const tempId = 'pend_' + Math.random().toString(36).slice(2);
  _pendingCards.push({ tempId, harness, title, at: Date.now() });
  return tempId;
}
export function setPendingSid(tempId: string, sid: string) {
  const p = _pendingCards.find((x) => x.tempId === tempId);
  if (p) p.sid = sid;
}
export function dropPending(tempId: string) { _pendingCards = _pendingCards.filter((x) => x.tempId !== tempId); }
/** Pending entries still worth showing for this harness, given the server list; prunes the store. */
export function livePending(harness: string, cards: TraceCard[] | null): PendingCard[] {
  const now = Date.now();
  _pendingCards = _pendingCards.filter((p) =>
    now - p.at < 180_000 && !(p.sid && (cards || []).some((c) => c.session_id === p.sid)));
  return _pendingCards.filter((p) => p.harness === harness);
}

// ── Per-conversation store (module-level, survives panel remount + tab switches) ────────────────
// The Conversation component used to hold msgs/busy/stream in component-local state, so switching
// conversations destroyed the optimistic user message AND the in-flight stream, that's why a
// message "sent" to one conversation vanished when you came back, and why only the turn that had
// already finished (reloadable from the server) ever showed. Hoisting this state here keeps every
// conversation's messages + run status alive in the background; streams write to the store by key,
// so switching is just a re-view and N concurrent turns all keep streaming.
// The store mechanics live in UI Core (createConversationStore); these thin typed wrappers keep
// every call site unchanged.
/** The browser a task is using, as the harness feed reports it: open or not, who has it, when the
 *  agent last acted. `epoch` counts openings, so a pane the person closed stays closed for THAT
 *  browser and comes back on its own for the next one. The live URL is not here: the pane reads it
 *  through the session's own route, because whoever holds it controls the browser. */
export type BrowserState = { open: boolean; control: 'agent' | 'user'; lastCallAt: number; lastTool: string; held: boolean; epoch: number;
  /** where the agent last acted on the page (the element's centre) and the page's viewport, for the ghost cursor */
  point?: { x: number; y: number } | null; viewport?: { w: number; h: number } };
export type ConvState = { msgs: Msg[]; busy: boolean; prevId: string | null; firstTurn: boolean; loaded: boolean; browser?: BrowserState };
export const convStore = createConversationStore();
export function getConvState(key: string): ConvState { return convStore.get(key) as ConvState; }
export function setConvState(key: string, patch: Partial<ConvState> | ((s: ConvState) => Partial<ConvState>)): void {
  convStore.set(key, patch);
}
export function useConvState(key: string): ConvState { return convStore.use(key) as ConvState; }

// ── realtime broadcast bus → conv store ──────────────────────────────────────────────────────────
// The gateway broadcasts every event of every session of a harness. We apply each event to the
// conv store keyed by the REAL session id, so any conversation renders live regardless of which tab
// (or none) started the turn, fixing "open a running session and see nothing until a hard refresh".
// `_busSuppress` holds session ids whose turn THIS tab is already rendering via its own POST stream
// (convKey === sid), so we don't double-apply deltas for those.
export const _busSuppress = new Set<string>();
// ── task_started / task_finished bookkeeping ────────────────────────────────────────────────
// Both live at module scope for the same reason the conversation store does: a turn outlives
// the component that started it (switch away, come back, reload).
// Wall-clock turn start, keyed by conv key then re-keyed to the real session id once allocated.
// Absent means "not observed by this browser" — duration is then omitted, never guessed.
const _turnStart = new Map<string, number>();
// A turn settles on whichever path wins: the SSE terminal event, or the read of its record
// (settleFromRecord). Reporting only the fast path would systematically under-count failures,
// because dropped terminal events are exactly what that read exists to repair.
const _finished = new Set<string>();
export function trackTaskFinished(sid: string, turnIndex: number, props: Record<string, string | number | boolean | null | undefined>): void {
  const key = `${sid}#${turnIndex}`;
  if (_finished.has(key)) return;
  _finished.add(key);
  const started = _turnStart.get(sid);
  if (started) _turnStart.delete(sid);
  track('task_finished', { ...props, turn_index: turnIndex,
                           duration_ms: started ? Math.round(performance.now() - started) : undefined });
}
/** Turn index = assistant messages so far - 1. One definition, used by both settle paths. */
export function turnIndexOf(msgs: Msg[]): number {
  return Math.max(0, msgs.filter((m) => m.role === 'assistant').length - 1);
}

// Sessions with a turn currently in flight, maintained from the bus (authoritative, no trace-card
// lag) so the Recents "working" dot is accurate the instant a turn starts/ends.
export const _runningSids = new Set<string>();
/** What the harness's feed last said of a session's turn: running or ended, that turn's response ID
 *  when the feed named it, and when the feed said it. A task list draws its dots from this first: a
 *  card read a moment before a start or an end still says the state before it. */
export interface FeedTurn { on: boolean; rid: string; at: number }
const _feedTurns = new Map<string, FeedTurn>();
const _feedSubs = new Set<() => void>();
let _feedVer = 0;
function feedTurn(sid: string, rid: string, on: boolean, harness = ''): void {
  if (!sid) return;
  const was = _feedTurns.get(sid);
  // an end names the turn it ends; without its ID it is the turn the feed saw start
  const id = rid || (!on && was ? was.rid : '');
  if (was && was.on === on && was.rid === id) return;      // every subscriber of the feed reports it
  _feedTurns.set(sid, { on, rid: id, at: Date.now() });
  if (on) _runningSids.add(sid); else _runningSids.delete(sid);
  _feedVer += 1;
  _feedSubs.forEach((f) => f());
  emitFeedTurn(sid, harness, on);      // Studio reads that setup's row again (lib/feed-turns)
}
export function feedTurnOf(sid: string): FeedTurn | undefined { return sid ? _feedTurns.get(sid) : undefined; }
/** The sessions the feed says are running now, each with when it said so. */
export function feedRunning(): [string, number][] {
  return [..._feedTurns].filter(([, t]) => t.on).map(([sid, t]) => [sid, t.at]);
}
/** Draws again on every turn start and end the feed reports (read them with feedTurnOf). */
export function useFeedTurns(): number {
  return useSyncExternalStore((f) => { _feedSubs.add(f); return () => { _feedSubs.delete(f); }; }, () => _feedVer, () => 0);
}
const _busFn: Record<string, { name: string; callId: string }> = {};
// A produced file reaches a tab through TWO channels by design: the tab's own POST stream renders
// the citation as it arrives (onFile), and the broadcast bus delivers the same event a moment after
// the stream ends and _busSuppress is lifted. The bus drops history replays, but this frame is
// live-forward and simply lands late, so both paths appended and one file rendered as two cards
// while the record held one (2026-09-07). With two delivery channels, applying the same event twice
// has to be a no-op: the answer's file list is a set keyed by file identity.
function withFile(files: RespFile[], f: RespFile): RespFile[] {
  const same = (x: RespFile) => (f.file_id ? x.file_id === f.file_id && x.container_id === f.container_id : x.filename === f.filename);
  return files.some(same) ? files : [...files, f];
}

function busUpdateLast(sid: string, fn: (a: AsstMsg) => void) {
  setConvState(sid, (s) => {
    const out = s.msgs.slice();
    for (let i = out.length - 1; i >= 0; i--) {
      if (out[i].role === 'assistant') { const a = { ...(out[i] as AsstMsg) }; fn(a); out[i] = a; break; }
    }
    return { msgs: out };
  });
}
// A turn's content from the feed goes to the answer still being drawn only. An answer already settled
// holds its record's whole text: the feed is a second channel and can run behind the record (a feed
// on another server tails the trace), and its tail written onto a settled answer printed it twice.
function busAppend(sid: string, fn: (a: AsstMsg) => void) {
  busUpdateLast(sid, (a) => { if (a.status === 'running') fn(a); });
}
// ── a turn joined while it runs ───────────────────────────────────────────────────────────────────
// A page opened in the middle of a turn has its text so far from the record, which is written every second or so and
// can be behind, and what comes next from the feed. What was said between the two was in neither. The feed also sends
// the turn's earlier events again, all of them from its start and numbered: followed without a hole, they are the
// whole turn, and what is drawn is drawn from them. With a hole (the server no longer has the start) nothing is known
// to be whole, the record's text stays with the live events after it, and the settled read puts the rest in place.
//
// A server that takes over a running turn counts its events from the start again, for the same answer, and may say once
// more what was said last. Then `before` is the answer up to there and `a` what the new count has brought; the turn is no
// longer known whole, so the record's answer takes its place once it has ended (_gapped). The new count
// may begin without the turn's `response.created` (`late`), and be all that a page opened after it gets: what was before is
// then what the page shows, the record's text or what it drew itself.
interface Joined {
  rid: string;
  next: number;
  /** what each number of this count was */
  taken: string[];
  a: AsstMsg;
  /** where each piece of `a`'s text ends, in characters that are not space */
  ends: number[];
  before: AsstMsg | null;
  /** it does not begin with the turn's start: a later count, whatever its first words are */
  late: boolean;
  /** the turn's start came once more: the feed sends the turn again from the start, if number 0 follows */
  again: boolean;
}
const _joined = new Map<string, Joined>();
const _joinedSoon = new Set<string>();
const emptyAnswer = (): AsstMsg => ({ role: 'assistant', blocks: [], files: [], status: 'running' });
const freshJoined = (rid: string): Joined => ({ rid, next: 0, taken: [], a: emptyAnswer(), ends: [], before: null, late: false, again: false });
/** What an event is, to know it again when it comes a second time. */
const sameAs = (ev: Record<string, unknown>) =>
  [ev.type, ev.output_index, ev.item_id ?? (ev.item as { id?: unknown } | undefined)?.id, ev.delta ?? ev.arguments].join('|');
/** Takes one event of a joined turn, each once. False: this turn is not followed. */
function followJoined(sid: string, rid: string, ev: Record<string, unknown>, replay: boolean): boolean {
  let j = _joined.get(sid);
  if (ev.type === 'harness.turn.started') {
    if (j && j.rid === rid) { j.again = replay; return true; }        // the same turn's start again, after a reconnect
    if (replay && rid) _joined.set(sid, freshJoined(rid));
    else _joined.delete(sid);
    return false;
  }
  const n = ev.sequence_number;
  // Not followed so far: sent again without the turn's start before it, or a page that drew the turn from its start gets
  // another server's count, which never begins with `response.created` for it.
  if (!j && rid && n === 0 && (replay || ev.type !== 'response.created')) _joined.set(sid, j = freshJoined(rid));
  if (!j || j.rid !== rid) return false;
  if (typeof n === 'number') {
    if (n === 0 && j.again && ev.type === 'response.created') _joined.set(sid, j = freshJoined(rid));   // all of it again, from the start
    else if (n < j.next) {
      if (n > 0 && j.taken[n] === sameAs(ev)) return true;            // a piece taken already
      j = { ...freshJoined(rid), next: n, before: wholeJoined(j) };   // another count has begun
      _joined.set(sid, j);
      _gapped.add(sid);
    }
    j.again = false;
    if (!j.before && n > j.next) { _joined.delete(sid); return false; }
    if (!j.before && n === 0 && ev.type !== 'response.created') j.late = true;
    j.next = n + 1;
    j.taken[n] = sameAs(ev);
  }
  foldPiece(sid, j.a, ev);
  const item = ev.item as { type?: string; call_id?: string; output?: unknown } | undefined;
  // the result of a step that began before the new count
  if (j.before && ev.type === 'response.output_item.added' && item?.type === 'function_call_output')
    j.before = { ...j.before, blocks: addResult(j.before.blocks, item.call_id || '', String(item.output ?? '')) };
  if (ev.type === 'response.output_text.delta') j.ends.push((j.ends[j.ends.length - 1] ?? 0) + bare(ev.delta as string).length);
  return true;
}
const bare = (t: string) => t.replace(/\s+/g, '');
const saidIn = (a: AsstMsg) => a.blocks.map((b) => (b.kind === 'text' && !b.error ? b.text : '')).join('');
const reasonedIn = (a: AsstMsg) => a.blocks.map((b) => (b.kind === 'tools' ? b.reasoning : '')).join('');
/** How much of `now` is in `had` already, in characters that are not space: all of it while it may still be a repeat of
 *  something said, then the pieces `had` ends with. */
function repeated(had: string, now: string, ends: number[]): number {
  if (had.includes(now)) return now.length;
  for (let i = ends.length - 1; i >= 0; i--) if (ends[i] <= had.length && had.endsWith(now.slice(0, ends[i]))) return ends[i];
  return 0;
}
/** `t` without its first `n` characters that are not space. */
function restOf(t: string, n: number): string {
  let i = 0;
  for (let left = n; left > 0 && i < t.length; i++) if (/\S/.test(t[i])) left--;
  return t.slice(i);
}
/** A joined turn's answer: what the new count brought goes after what was there before it, nothing twice. */
function wholeJoined(j: Joined): AsstMsg {
  if (!j.before) return j.a;
  const had = saidIn(j.before);
  let skip = repeated(bare(had), bare(saidIn(j.a)), j.ends);
  const cut = skip > 0 && /\s$/.test(had);
  // the record's steps carry no call id: those are known by their name and arguments
  const steps = j.before.blocks.flatMap((b) => (b.kind === 'tools' ? b.steps : []));
  const known = (x: ToolStep) => steps.some((y) => (x.callId && y.callId ? x.callId === y.callId : x.name === y.name && x.args === y.args));
  const reasoned = bare(reasonedIn(j.before));
  let blocks = j.before.blocks;
  for (const b of j.a.blocks) {
    if (b.kind === 'text') {
      if (b.error) { blocks = blocks.some((x) => isErrorBlock(x)) ? blocks : [...blocks, b]; continue; }
      const own = bare(b.text).length;
      const rest = skip ? restOf(b.text, skip) : b.text;
      const t = cut && skip ? rest.trimStart() : rest;
      skip = Math.max(0, skip - own);
      if (t) blocks = addText(blocks, t);
    } else {
      if (b.reasoning && !reasoned.includes(bare(b.reasoning))) blocks = addReasoning(blocks, b.reasoning);
      for (const x of b.steps) {
        if (!known(x)) blocks = addStep(blocks, x);
        else blocks = fillStep(blocks, x) ?? (x.result !== undefined && x.callId ? addResult(blocks, x.callId, x.result) : blocks);
      }
    }
  }
  return { ...j.a, blocks, files: j.a.files.reduce(withFile, j.before.files) };
}
const drawn = (a: AsstMsg) => a.blocks.reduce((n, b) => n + (b.kind === 'text' ? b.text.replace(/\s+/g, '').length : b.steps.length), 0);
/** The answers followed from their start to their end: whole as drawn, unless the record holds more. */
const _followed = new Set<string>();
/** Draws the joined turn in place of the record's text so far, once it holds as much. True: it is what the page shows. */
function drawJoined(sid: string): boolean {
  const j = _joined.get(sid);
  let shown = false;
  if (j) busAppend(sid, (a) => {
    // What the feed sent does not begin as the answer does: it is a later count alone, and goes after what is there.
    const begins = bare(saidIn(a)), sent = bare(saidIn(j.a)).slice(0, j.ends.find((x) => x > 0) ?? 0);
    const later = !j.before && (j.late || (!!begins && !begins.startsWith(sent.slice(0, begins.length))));
    if (later) _gapped.add(sid);
    // the record knew more of what was said before the new count: that goes on from the record's text
    if (later || (j.before && drawn(wholeJoined(j)) < drawn(a))) j.before = { ...a };
    const w = wholeJoined(j);
    if (drawn(w) >= drawn(a)) { shown = true; a.blocks = w.blocks; a.files = w.files.reduce(withFile, a.files); }
  });
  return shown;
}
/** The earlier events come in one burst: drawn once, after it. */
function drawJoinedSoon(sid: string): void {
  if (_joinedSoon.has(sid)) return;
  _joinedSoon.add(sid);
  setTimeout(() => { _joinedSoon.delete(sid); drawJoined(sid); }, 50);
}
const PIECES = new Set(['response.reasoning_summary_text.delta', 'response.output_item.added', 'response.function_call_arguments.done',
  'response.output_text.delta', 'response.output_text.annotation.added', 'error']);
/** One event's part of an answer. */
function foldPiece(sid: string, a: AsstMsg, ev: Record<string, unknown>): void {
  switch (ev.type as string) {
    case 'response.reasoning_summary_text.delta': a.blocks = addReasoning(a.blocks, ev.delta as string); break;
    case 'response.output_item.added': {
      const item = ev.item as Record<string, unknown>;
      if (item?.type === 'function_call_output') a.blocks = addResult(a.blocks, (item.call_id as string) || '', String(item.output ?? ''));
      break;
    }
    case 'response.function_call_arguments.done': {
      const fn = _busFn[`${sid}:${ev.output_index}`] || { name: 'tool', callId: '' };
      a.blocks = addStep(a.blocks, { name: fn.name, args: (ev.arguments as string) || '', callId: fn.callId }); break;
    }
    case 'response.output_text.delta': a.blocks = addText(a.blocks, ev.delta as string); break;
    case 'response.output_text.annotation.added': {
      const c = ev.annotation as Record<string, unknown>;
      if (c?.type === 'container_file_citation') a.files = withFile(a.files, { container_id: c.container_id as string, file_id: c.file_id as string, filename: c.filename as string });
      break;
    }
    case 'error': a.blocks = withError(a.blocks, (ev.message as string) || 'stream error'); break;
  }
}
function applyBusEvent(sid: string, responseId: string, ev: Record<string, unknown>, replay = false) {
  if (!sid) return;
  const t = ev.type as string;
  // The tab that runs the turn ignores the feed's copy of its own deltas (its POST stream owns
  // them), but the browser notices travel on the feed alone: they pass, they are state, not deltas.
  if (_busSuppress.has(sid) && !t.startsWith('browser.')) return;        // initiating tab's POST stream owns this one
  if (t === 'response.output_item.added') {
    const item = ev.item as Record<string, unknown>;
    if (item?.type === 'function_call') _busFn[`${sid}:${ev.output_index}`] = { name: item.name as string, callId: (item.call_id as string) || '' };
  }
  const j = _joined.get(sid);
  // the very number that comes next, in the one count the page has followed: no part is missing before this event
  const due = !!j && j.rid === responseId && !j.before && ev.sequence_number === j.next;
  const joined = followJoined(sid, responseId, ev, replay);
  // History catch-up frames change nothing by themselves: a turn's progress so far is loaded from the record
  // (GET /v1/sessions/{sid}/turns, msgsFromTurns), and applying the same events after it would draw them twice. They
  // are only followed (followJoined), and drawn in place of the record's text when they hold the whole turn.
  if (replay) { if (joined) drawJoinedSoon(sid); return; }
  // A question still waits, and this is another turn's: the one its answer started when the answer arrived and only the
  // reply to it was lost. It is not the asking turn's to take: written there, it read as done and the chain moved on.
  if (t !== 'harness.turn.started' && !t.startsWith('browser.')) {
    const st = getConvState(sid);
    const last = st.msgs[st.msgs.length - 1];
    if (last?.role === 'assistant' && last.inputRequest && last.status !== 'running' && responseId && st.prevId && responseId !== st.prevId) return;
  }
  // the clock first: every live-forward event, at the moment it arrived (a start opens a new one)
  if (t !== 'harness.turn.started' && !t.startsWith('browser.')) {
    busUpdateLast(sid, (a) => { if (a.status === 'running' || a.clock) a.clock = reduceTurn(a.clock || newTurn(), ev as { type: string }, Date.now()); });
  }
  if (PIECES.has(t)) {
    if (joined) drawJoined(sid);
    // a file and an error reach an answer that has ended, too
    else (t === 'error' || t === 'response.output_text.annotation.added' ? busUpdateLast : busAppend)(sid, (a) => foldPiece(sid, a, ev));
    return;
  }
  if (FEED_ENDS.has(t)) {
    // Followed to its end without a hole, the answer stays as it stands, each step where it was taken: the record keeps
    // the steps apart from the text and would put them first.
    if (joined && drawJoined(sid) && due && !_joined.get(sid)?.before) { _gapped.delete(sid); _followed.add(sid); }
    _joined.delete(sid);
  }
  switch (t) {
    case 'harness.turn.started': {
      // Ignore a REPLAYED start of a turn we've already finished (its response_id is our last prevId):
      // a stale/duplicate start would otherwise append a phantom "Working…" turn that never completes.
      if (responseId && getConvState(sid).prevId === responseId) return;
      setConvState(sid, (s) => {
        const last = s.msgs[s.msgs.length - 1];
        if (last && last.role === 'assistant' && (last as AsstMsg).status === 'running') return {}; // already showing it
        const user = String((ev.user_text as string) || '');
        const add: Msg[] = [];
        if (user) add.push({ role: 'user', text: user });
        add.push({ role: 'assistant', blocks: [], files: [], status: 'running', clock: newTurn({ startedAt: Date.now() }) });
        return { msgs: [...s.msgs, ...add], busy: true, loaded: true };
      });
      break;
    }
    case 'response.completed':
      busUpdateLast(sid, (a) => { a.status = 'done'; }); setConvState(sid, { busy: false, prevId: responseId, firstTurn: false }); break;
    case 'response.incomplete': {
      // the event carries why (max_steps | timeout | interrupted) and the server's sentence when it
      // sent one; the stored record has the same fields, so a reload agrees with what the live turn
      // showed
      const inc = (ev.response as { incomplete_details?: { reason?: string; detail?: string } } | undefined)?.incomplete_details;
      busUpdateLast(sid, (a) => { a.status = 'incomplete'; if (inc?.reason) a.incompleteReason = inc.reason; if (inc?.detail) a.incompleteDetail = inc.detail; a.inputRequest = inputRequestOf(ev.response); });
      setConvState(sid, { busy: false, prevId: responseId, firstTurn: false }); break;
    }
    case 'response.failed': {
      // A user Stop arrives as response.failed with reason/status "cancelled", show it as
      // Cancelled, not Failed (the session card + turn record already say cancelled).
      const wasCancelled = ev.reason === 'cancelled'
        || (ev.response as Record<string, unknown> | undefined)?.status === 'cancelled';
      busUpdateLast(sid, (a) => { a.status = wasCancelled ? 'cancelled' : 'failed'; });
      setConvState(sid, { busy: false, prevId: responseId, firstTurn: false }); break;
    }
    // ── the task's browser (the browser plug's live view) ──
    case 'browser.opened':
      setConvState(sid, (st) => ({ browser: { open: true, control: 'agent', lastCallAt: Number(ev.at) * 1000 || Date.now(), lastTool: '', held: false,
                                              epoch: (st.browser?.epoch ?? 0) + 1 } })); break;
    case 'browser.call':
    case 'browser.held':
      setConvState(sid, (st) => ({ browser: { ...(st.browser ?? { control: 'agent', epoch: 1 }), open: true,
                                              lastCallAt: Number(ev.at) * 1000 || Date.now(), lastTool: String(ev.tool || ''), held: t === 'browser.held',
                                              ...(ev.point && typeof ev.point === 'object' ? { point: ev.point as { x: number; y: number } } : {}),
                                              ...(ev.viewport && typeof ev.viewport === 'object' ? { viewport: ev.viewport as { w: number; h: number } } : {}) } as BrowserState })); break;
    case 'browser.control':
      setConvState(sid, (st) => (st.browser ? { browser: { ...st.browser, control: ev.control === 'user' ? 'user' : 'agent', held: false } } : {})); break;
    case 'browser.closed':
      setConvState(sid, (st) => (st.browser ? { browser: { ...st.browser, open: false, held: false } } : {})); break;
  }
}
// ── a voice call's turns → conv store ─────────────────────────────────────────────────────────────
// A call on a Realtime setup is held in a task, and its turns are that task's conversation, drawn as a text task's
// are (Richard 11-30: "the session's conversation history is streamed in realtime, including the steps, thinking and
// tool use, all visualized the same as the chat history"). The task's live events (GET /v1/sessions/{sid}/events,
// call/voiceCall.ts) carry the caller's words as they are transcribed (`realtime.input_transcript.delta`, drawn as a line
// that grows at the end of the conversation while they speak) and whole once final (`realtime.input_transcript.done`,
// one per utterance, which takes the growing line's place where the record keeps it), and each of the
// model's turns as the same Responses events a text turn's stream does, each with `response_id` (the turn's id in the
// task's record). They are folded here by the same dispatcher and the same block helpers as send's, one answer per
// turn as the record keeps them, so a call reads exactly like a text task and reads the same once it is read again
// from the record: the caller's words as their message, the spoken answer as the agent's prose, a tool call with its
// result as a step.

/** The messages of a call that are not the record's yet, at its end: every answer still drawn as running is closed as
 *  it stands (its stream was left with the call), so nothing reads as working after the call is over. */
function closeRunning(msgs: Msg[], at: number): Msg[] {
  return msgs.map((m) => {
    if (m.role !== 'assistant' || (m as AsstMsg).status !== 'running') return m;
    const a = m as AsstMsg;
    return { ...a, status: 'done', ...(a.clock && a.clock.status === 'running' ? { clock: finish(a.clock, 'completed', at) } : {}) };
  });
}

/** The answer drawn for a turn of a call (its response id), or -1. */
const answerOf = (msgs: Msg[], rid: string) => (rid ? msgs.findIndex((m) => m.role === 'assistant' && (m as AsstMsg).clock?.id === rid) : -1);

/** The caller's words in the conversation: before the answer of `turn` (the turn they are the input of, when it has
 *  already begun: the words are often transcribed after the model began answering them), else at the end, where the
 *  next turn's answer follows them. */
export function placeUtterance(msgs: Msg[], text: string, turn: string | null = null): Msg[] {
  const u: UserMsg = { role: 'user', text };
  const i = answerOf(msgs, turn || '');
  return i < 0 ? [...msgs, u] : [...msgs.slice(0, i), u, ...msgs.slice(i)];
}

export interface CallFeed {
  /** one of the task's live events */
  fold(ev: Record<string, unknown>): void;
  /** the call is over: whatever is still drawn as running is closed as it stands */
  end(): void;
}

/** Folds a call's live events into the conversation of task `sid` (its store key). While it folds, the setup's own
 *  feed leaves this task's deltas alone (as for a turn this tab streams), so nothing is drawn twice; a turn already
 *  drawn (the same response id) is drawn once. */
export function callFeed(sid: string): CallFeed {
  _busSuppress.add(sid);
  // running from here, and over the moment the call is (`end`): the server's own word of either comes seconds later
  feedTurn(sid, '', true);
  let over = false;
  const heard = new Set<string>();
  // a turn's content goes to that turn's answer while it is being said, never to another, nor to one already closed
  // (the last answer being said, for an event that names no turn)
  const upd = (rid: string, fn: (a: AsstMsg) => void) => setConvState(sid, (s) => {
    let i = answerOf(s.msgs, rid);
    if (!rid) for (let j = s.msgs.length - 1; j >= 0 && i < 0; j--) if (s.msgs[j].role === 'assistant') i = j;
    if (i < 0 || (s.msgs[i] as AsstMsg).status !== 'running') return {};
    const a = { ...(s.msgs[i] as AsstMsg) };
    fn(a);
    const out = s.msgs.slice();
    out[i] = a;
    return { msgs: out };
  });
  // one dispatcher per turn: its tool calls are paired by their place in that turn's output
  const turns = new Map<string, ReturnType<typeof createResponsesDispatcher>>();
  const turnOf = (rid: string) => {
    let d = turns.get(rid);
    if (d) return d;
    d = createResponsesDispatcher({
      onReasoningDelta: (x: string) => upd(rid, (a) => { a.blocks = addReasoning(a.blocks, x); }),
      onToolCall: (name: string, args: string, callId: string) => upd(rid, (a) => { a.blocks = addStep(a.blocks, { name, args, callId }); }),
      onToolResult: (callId: string, output: string) => upd(rid, (a) => { a.blocks = addResult(a.blocks, callId, output); }),
      onTextDelta: (x: string) => upd(rid, (a) => { a.blocks = addText(a.blocks, x); }),
      onFile: (f: RespFile) => upd(rid, (a) => { a.files = withFile(a.files, f); }),
      onError: (msg: string) => upd(rid, (a) => { a.blocks = withError(a.blocks, msg); }),
      onDone: (status: string, response: unknown) => {
        const inc = (response as { incomplete_details?: { reason?: string; detail?: string } } | undefined)?.incomplete_details;
        upd(rid, (a) => {
          // a turn the caller cut off by speaking over it ends cancelled, as the record keeps it
          a.status = status === 'completed' ? 'done'
            : (['failed', 'cancelled', 'incomplete'].includes(status) ? status as AsstMsg['status'] : 'failed');
          if (status === 'incomplete' && inc?.reason) a.incompleteReason = inc.reason;
          if (status === 'incomplete' && inc?.detail) a.incompleteDetail = inc.detail;
        });
      },
    });
    turns.set(rid, d);
    return d;
  };
  const str = (v: unknown) => (typeof v === 'string' ? v : '');
  // the caller's words still being said, by their message id: the line drawn for them, which grows with each piece
  const saying = new Map<string, UserMsg>();
  return {
    fold(ev) {
      if (over || !ev || typeof ev.type !== 'string') return;
      const t = ev.type;
      if (t === 'realtime.input_transcript.delta') {
        const id = str(ev.item_id), piece = str(ev.delta);
        if (!id || !piece || heard.has(id)) return;
        setConvState(sid, (s) => {
          const was = saying.get(id);
          const i = was ? s.msgs.indexOf(was) : -1;
          const now: UserMsg = { role: 'user', text: (i >= 0 ? (s.msgs[i] as UserMsg).text : '') + (i >= 0 ? piece : piece.trimStart()) };
          saying.set(id, now);
          if (i >= 0) { const out = s.msgs.slice(); out[i] = now; return { msgs: out }; }
          return { msgs: [...s.msgs, now], loaded: true };
        });
        return;
      }
      if (t === 'realtime.input_transcript.done') {
        const text = str(ev.transcript).trim();
        const id = str(ev.item_id);
        if (id && heard.has(id)) return;
        // the words whole take the place of the line drawn while they were said: where the record keeps them
        const live = id ? saying.get(id) : undefined;
        if (id) saying.delete(id);
        if (!text) {
          if (live) setConvState(sid, (s) => ({ msgs: s.msgs.filter((m) => m !== live) }));
          return;
        }
        if (id) heard.add(id);
        setConvState(sid, (s) => ({ msgs: placeUtterance(live ? s.msgs.filter((m) => m !== live) : s.msgs, text,
          str(ev.response_id) || null), loaded: true }));
        return;
      }
      const resp = ev.response as { id?: unknown } | undefined;
      const rid = str(ev.response_id) || str(resp?.id);
      if (t === 'response.created' || (t === 'response.in_progress' && rid)) {
        // each turn is an answer of its own, as each turn of a text task (and of the task's record) is; once
        if (answerOf(getConvState(sid).msgs, rid) < 0) {
          const at = Date.now();
          setConvState(sid, (s) => ({ msgs: [...s.msgs, { role: 'assistant', blocks: [], files: [], status: 'running',
            clock: reduceTurn(newTurn({ startedAt: at }), ev as { type: string }, at) }], loaded: true }));
          return;
        }
      }
      upd(rid, (a) => { a.clock = reduceTurn(a.clock || newTurn(), ev as { type: string }, Date.now()); });
      turnOf(rid).dispatch(ev as Parameters<ReturnType<typeof createResponsesDispatcher>['dispatch']>[0]);
    },
    end() {
      if (over) return;
      over = true;
      _busSuppress.delete(sid);
      feedTurn(sid, '', false);
      setConvState(sid, (s) => ({ msgs: closeRunning(s.msgs, Date.now()) }));
    },
  };
}

/** How many exchanges a conversation holds: each of the caller's messages, and an answer before the first of them
 *  (a greeting). The record and the live drawing may split an exchange's answer differently; they agree on these. */
function exchanges(ms: Msg[]): number {
  const users = ms.filter((x) => x.role === 'user').length;
  return users + (ms.length && ms[0].role === 'assistant' ? 1 : 0);
}

/** A call's task read again from its record once the call is over (the record is the conversation: a reload, or a
 *  finished call, reads like any task). It is read at once and again after each of `waits` while the record still
 *  holds fewer exchanges than were drawn live (it writes each exchange as it completes, a moment after it ends); the
 *  live drawing stays where the record never catches up. The clocks the live answers had are kept only where the
 *  record holds the same answers, one for one. Resolves to the turns read (null when none could be). */
export async function readCallRecord(sid: string, waits: readonly number[] = [0, 1500, 3000, 6000],
  still: () => boolean = () => true): Promise<SessionTurn[] | null> {
  let at = 0, got: SessionTurn[] | null = null;
  const answers = (ms: Msg[]) => ms.filter((x) => x.role === 'assistant').length;
  for (let i = 0; i < waits.length; i++) {
    if (waits[i] > at) { await new Promise((r) => setTimeout(r, waits[i] - at)); at = waits[i]; }
    if (!still()) return got;
    let read: Awaited<ReturnType<typeof loadSessionTurns>>;
    try { read = await loadSessionTurns(sid); } catch { continue; }
    if (read.missing || !still()) return got;
    got = read.turns;
    const { msgs: m } = msgsFromTurns(read.turns);
    const cur = getConvState(sid);
    if (exchanges(m) >= exchanges(cur.msgs)) {
      setConvState(sid, (s) => ({ msgs: answers(m) === answers(s.msgs) ? carryClocks(m, s.msgs) : m,
        prevId: read.lastResponseId, firstTurn: false, loaded: true, busy: false }));
      return got;
    }
  }
  return got;
}

/** The browser pane on a harness page: whether it is showing, how (docked beside the conversation
 *  or full screen), and which browsers the person closed (by session and epoch) so a closed pane stays closed for that browser and comes
 *  back for the next. The page header's Browser control and the conversation share this state. */
export type PaneMode = 'docked' | 'full';
export type PaneState = { open: boolean; mode: PaneMode; dismissed: Record<string, number> };
const _pane = new Map<string, PaneState>();
const _paneSubs = new Set<() => void>();
const _paneDefault: PaneState = { open: false, mode: 'docked', dismissed: {} };
export function getPaneState(h: string): PaneState { return _pane.get(h) ?? _paneDefault; }
export function setPaneState(h: string, patch: Partial<PaneState>): void {
  _pane.set(h, { ...getPaneState(h), ...patch }); _paneSubs.forEach((f) => f());
}
export function usePaneState(h: string): PaneState {
  return useSyncExternalStore((f) => { _paneSubs.add(f); return () => { _paneSubs.delete(f); }; }, () => getPaneState(h), () => _paneDefault);
}
/** What the session's route says about its browser, folded into the store (the feed keeps it fresh
 *  from there). Called when a task is opened, so a browser that was already running shows. */
export function seedBrowserState(sid: string, info: { open: boolean; control?: string; last_call_at?: number | null; last_tool?: string;
                                                       viewport?: { w: number; h: number } | null } | null): void {
  if (!sid || !info) return;
  setConvState(sid, (st) => {
    if (!info.open) return st.browser ? { browser: { ...st.browser, open: false } } : {};
    return { browser: { open: true, control: info.control === 'user' ? 'user' : 'agent', lastCallAt: (Number(info.last_call_at) || 0) * 1000,
                        lastTool: String(info.last_tool || ''), held: false, epoch: st.browser?.epoch || 1,
                        ...(info.viewport && info.viewport.w > 0 ? { viewport: info.viewport } : {}) } };
  });
}
// ── settling a busy conversation from its record ────────────────────────────────────────────────
// A turn's live text arrives on its own stream or the setup's live feed; its END must not depend on
// either of them arriving. Each busy conversation on screen is listed here and reads its record once
// (settleFromRecord) whenever something says the end may have passed unseen: the setup's live feed
// came up again (whatever ended while it was down went to no one), the workspace watch (its task
// cards read every few seconds while one runs: lib/workspace-feed) reported the end of its task, or
// its own stream ended before the turn did.
interface Settler { harness: string; sid: () => string | null; settle: (waits: readonly number[]) => void }
const _settlers = new Set<Settler>();
/** The re-reads of one settle, ms from its start: the record can trail the end it reports by seconds. */
export const SETTLE_NOW = [0, 1000, 2000, 4000] as const;
/** After the workspace watch's end frame: the setup's own feed first gets a beat to deliver the end. */
export const SETTLE_AFTER_FEED = [1000, 2000, 4000] as const;
const FEED_ENDS = new Set(['response.completed', 'response.failed', 'response.incomplete']);
/** The open's read of a task's record: one quiet second try, and an end (lib/settle). */
const LOAD_READ = { within: 30_000, firstTry: 20_000 };
// Turns whose own stream ended before the turn did. The feed drew the rest, but what was said
// between the stream's last byte and the feed taking over reached no one (the feed's copy was
// suppressed for this tab meanwhile), so the settled read puts the record's whole answer in place.
// A turn opened while it ran is one too: its text so far was the record's, and the feed drew the rest.
const _gapped = new Set<string>();
let _wsFeedOff: (() => void) | null = null;
function onWorkspaceFrame(f: FeedFrame): void {
  if (!FEED_ENDS.has(f.type)) return;
  _settlers.forEach((s) => { if (s.sid() === f.session_id) s.settle(SETTLE_AFTER_FEED); });
}
function addSettler(s: Settler): () => void {
  _settlers.add(s);
  // one listener for the page, on the tab's one workspace watch (lib/workspace-feed), while any waits
  if (!_wsFeedOff) _wsFeedOff = subscribeWorkspaceFeed(onWorkspaceFrame);
  return () => {
    _settlers.delete(s);
    if (!_settlers.size && _wsFeedOff) { _wsFeedOff(); _wsFeedOff = null; }
  };
}

// ONE connection per setup in a tab, however many surfaces listen (a setup page's task list and its
// conversation both do): two connections applied every delta of a turn drawn from the feed twice.
interface Bus { stop: () => void; listeners: Set<{ current?: () => void }> }
const _buses = new Map<string, Bus>();
const TURN_EDGES = new Set(['harness.turn.started', 'response.completed', 'response.failed', 'response.incomplete']);
function onBusMsg(harnessId: string, m: BusMsg): void {
  const t = (m.event as Record<string, unknown>)?.type as string;
  // track in-flight sessions (authoritative for the Recents dot) regardless of suppress/replay:
  // a replayed start still tells us the session is live (its terminal event clears it).
  if (t === 'harness.turn.started') feedTurn(m.session_id, m.response_id || '', true, harnessId);
  else if (t === 'response.completed' || t === 'response.failed' || t === 'response.incomplete') feedTurn(m.session_id, m.response_id || '', false, harnessId);
  // a voice call's start and end move the lists alone: what is said in it is drawn by the call (callFeed) or the record
  if (!(m.event as Record<string, unknown>)?.realtime) applyBusEvent(m.session_id, m.response_id, m.event || {}, Boolean(m.replay));
  if (TURN_EDGES.has(t)) _buses.get(harnessId)?.listeners.forEach((l) => { try { l.current?.(); } catch { /* one listener never stops the rest */ } });
}
function onBusState(harnessId: string, s: 'up' | 'down'): void {
  if (s !== 'up') return;
  // connected, or connected again: each busy conversation of this setup reads its record once
  _settlers.forEach((x) => { if (x.harness === harnessId) x.settle([0]); });
}
export function useHarnessBus(harnessId: string, onActivity?: () => void) {
  const cb = useRef(onActivity);
  cb.current = onActivity;
  useEffect(() => {
    if (!harnessId) return;
    let bus = _buses.get(harnessId);
    if (!bus) {
      const b: Bus = { stop: () => {}, listeners: new Set() };
      _buses.set(harnessId, b);
      b.stop = subscribeHarnessEvents(harnessId, (m) => onBusMsg(harnessId, m), (s) => onBusState(harnessId, s));
      bus = b;
    }
    const mine = bus;
    mine.listeners.add(cb);
    return () => {
      mine.listeners.delete(cb);
      if (!mine.listeners.size && _buses.get(harnessId) === mine) { mine.stop(); _buses.delete(harnessId); }
    };
  }, [harnessId]);
}


// ── the turn controller ────────────────────────────────────────────────────────────────────────
/**
 * One conversation's lifecycle: bind to the store, load history, run turns, settle them.
 *
 * Owns NO composer state on purpose. `send(text, files)` is given what to send, so the composer that
 * drives it keeps its own text.
 */
export function useConversationTurn({ harnessId, sessionId, target, onRan, onSession, onSendStart, onRefused, onMissing, extraHeaders }: {
  harnessId: string;
  sessionId: string | null;
  target: ChatTarget;
  onRan: () => void;
  onSession?: (sid: string) => void;
  /** a message the composer has back: a first one the server refused or never took, or any one sent while its
   *  task was still working (`why`: the server's words for that, which the thread then does not carry) */
  onRefused?: (text: string, files: { name: string; dataUri: string }[], why?: string) => void;
  /** the task no longer exists (its feed answers 404, it was deleted): the thread must let go of it */
  onMissing?: (sid: string) => void;
  /** Fired the instant a send is accepted, so a view can clear its composer. */
  onSendStart?: () => void;
  /** App-auth pass-through header values for this harness. */
  extraHeaders?: () => Record<string, string>;
}) {
  const genId = useId();
  const [boundSid, setBoundSid] = useState<string | null>(null);
  // an answer to a question that did not go through, and why: its question is still asked, to be answered again
  const [answerFailed, setAnswerFailed] = useState<{ id: string; message: string; param: string } | null>(null);
  const sidRef = useRef<string | null>(sessionId);
  // Synchronous send latch — see the comment in send(). React state cannot gate two calls that
  // land in the same tick, because neither has re-rendered yet.
  const sendingRef = useRef(false);
  useEffect(() => { if (sessionId) sidRef.current = sessionId; }, [sessionId]);
  const convKey = sessionId ?? boundSid ?? `new-${genId}`;
  const convKeyRef = useRef(convKey);
  convKeyRef.current = convKey;
  const conv = useConvState(convKey);
  const msgs = conv.msgs;
  const busy = conv.busy;
  const prevId = conv.prevId;
  const firstTurn = conv.firstTurn;
  const setMsgs = (u: Msg[] | ((m: Msg[]) => Msg[])) =>
    setConvState(convKeyRef.current, (s) => ({ msgs: typeof u === 'function' ? (u as (m: Msg[]) => Msg[])(s.msgs) : u }));
  const setBusy = (b: boolean) => setConvState(convKeyRef.current, { busy: b });
  // The send latch is released when the send's own stream ends (its finally). A turn can also
  // settle off that stream, through the broadcast bus or the read of its record (settleFromRecord)
  // finding the terminal status: busy then goes false and the composer re-enables while the latch stays set,
  // and every later message is dropped at the guard, silently (OSS Playwright, 2026-09-07: a task
  // took three turns and then none). Idle releases the latch; the double-click guard is unaffected
  // because the clicks it collapses land before any render.
  useEffect(() => { if (!busy) sendingRef.current = false; }, [busy]);
  const setPrevId = (id: string | null) => setConvState(convKeyRef.current, { prevId: id });
  const setFirstTurn = (b: boolean) => setConvState(convKeyRef.current, { firstTurn: b });
  const [loading, setLoading] = useState(false);
  // The task's record could not be read on open (not a 404: a 5xx, the network, a body that is not
  // its turns). Nothing was written from it: the store keeps what it held, and the page says the
  // read failed, with Try again (`reload`). Until a read succeeds, a message is not sent from here,
  // since the conversation it would follow is not known.
  const [loadFailed, setLoadFailed] = useState(false);
  const loadFailedRef = useRef(false);
  loadFailedRef.current = loadFailed;
  const [loadTry, setLoadTry] = useState(0);
  const loadSeq = useRef(0);
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const onMissingRef = useRef(onMissing);
  onMissingRef.current = onMissing;
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  // Stop is one-shot: disabled the moment it is clicked so a slow cancel cannot be spammed.
  // It belongs to the conversation it was clicked in: another one opened here does not read as stopping.
  const [stoppingIn, setStoppingIn] = useState<string | null>(null);
  const stopping = stoppingIn === convKey;
  useEffect(() => { setStoppingIn(null); }, [busy]);
  // The send that makes a new task, until its task has an id: a Stop clicked before then is kept here, and goes out
  // once as the id comes.
  const firstSend = useRef<{ stop: boolean } | null>(null);

  // The shape of a task, never its content. No prompt, no file name, no title.
  const taskFacts = () => ({
    harness_kind: oobById(harnessId) ? 'builtin' : 'custom',
    base: target.baseId || null,
    model: target.model || null,
    workspace_id: getCurrentWorkspaceRef()?.id || null,
  });
  const factsRef = useRef(taskFacts);
  factsRef.current = taskFacts;

  const updateLast = (fn: (a: AsstMsg) => void) =>
    setMsgs((m) => { const out = m.slice(); for (let i = out.length - 1; i >= 0; i--) { if (out[i].role === 'assistant') { const a = { ...(out[i] as AsstMsg) }; fn(a); out[i] = a; break; } } return out; });


  // Load a session's chat history into the store, reconciling against the AUTHORITATIVE backend.
  // Opening a session always checks the real turn status: a session the backend reports terminal is
  // shown done with its content even if the store was left stuck at busy:true (e.g. a terminal bus
  // event was dropped on a full queue / reconnect race), which previously stranded it at "Working…"
  // until a hard refresh. A genuinely in-flight turn keeps its live placeholder for the bus to stream.
  // A read that fails (one quiet second try, then an end: lib/settle) writes nothing: an empty answer
  // here would open the task empty, or wipe a live turn and end it.
  useEffect(() => {
    const seq = ++loadSeq.current;
    const current = () => seq === loadSeq.current;
    setLoadFailed(false);
    const existing = getConvState(convKey);
    if (!sessionId) { setLoading(false); if (!existing.loaded) setConvState(convKey, { loaded: true }); return; }
    // Already loaded, idle, and has content → trust it (no refetch on every open).
    if (existing.loaded && !existing.busy && existing.msgs.length) { setLoading(false); return; }
    setLoading(true);
    readSettled((signal) => loadSessionTurns(sessionId, signal), LOAD_READ).then(({ turns, lastResponseId, missing }) => {
      if (missing) {
        // a deleted task: nothing to show and nothing to send to (a follow-up typed into one ran on
        // the deleted session and billed, 2026-09-07); the page lets go of it
        if (current()) setLoading(false);
        onMissing?.(sessionId); return;
      }
      const { msgs: m, running } = msgsFromTurns(turns);
      const cur = getConvState(convKey);
      if (!running) {
        // Backend is terminal → authoritative for what it holds; a refused or unsent tail stays.
        setConvState(convKey, { msgs: keepUnrecordedTail(m, cur.msgs), prevId: lastResponseId, firstTurn: false, loaded: true, busy: false });
      } else if (!cur.msgs.length) {
        // In-flight with nothing local yet → load the turn's progress-so-far (the backend
        // reconstructs a running turn's partial output from its durable trace) and let the bus
        // stream new events on top. If the trace was still empty this is just the placeholder.
        setConvState(convKey, { msgs: m, prevId: lastResponseId, firstTurn: false, loaded: true, busy: true });
        _gapped.add(sessionId);
        drawJoined(sessionId);
        // it ended while this record was on its way: the feed's end frame found nothing here to end
        if (feedTurnOf(sessionId)?.on === false) settleSoonRef.current(SETTLE_NOW);
      } else {
        // In-flight and we already hold live msgs (switched away/back mid-turn) → keep them.
        setConvState(convKey, { loaded: true });
      }
      if (current()) setLoading(false);
    }).catch(() => {
      if (!current()) return;
      setLoading(false);
      setLoadFailed(true);
    });
  }, [convKey, sessionId, loadTry]); // eslint-disable-line react-hooks/exhaustive-deps

  /**
   * ONE read of the record, settling the turn when the record says it has ended: the repair for a
   * turn whose end no stream delivered (a dropped or stalled stream, a feed that was down, a
   * terminal frame dropped on a full queue). 'running' and 'behind' (the record does not hold this
   * turn yet) change nothing; 'skip': not this read's to settle (the send's own stream owns its
   * turn, or the conversation moved to another task). Throws when the record cannot be read.
   */
  async function settleFromRecord(sid: string): Promise<'settled' | 'running' | 'behind' | 'skip'> {
    const here = () => (sessionIdRef.current ?? sidRef.current) === sid;
    if (sendingRef.current || !here()) return 'skip';     // the send's own stream owns its turn
    const { turns, lastResponseId, missing } = await loadSessionTurns(sid);
    if (!mounted.current || sendingRef.current || !here()) return 'skip';
    if (missing) { onMissingRef.current?.(sid); return 'skip'; }
    // only settle on the turn being waited for: while the server still lists one turn fewer than
    // this thread holds, the new turn has no record yet (a slow accept), so this is not its end
    if (!turns.length || turns.length < getConvState(convKeyRef.current).msgs.filter((x) => x.role === 'assistant').length) return 'behind';
    const last = turns[turns.length - 1];
    if (!TERMINAL_TURN.has(String(last.status || ''))) return 'running';
    const { msgs: m } = msgsFromTurns(turns);
    // The OTHER settle path. SSE is best-effort; a dropped terminal event lands here instead, and
    // instrumenting only the fast path would bias the success rate — the one metric this event
    // exists to measure — upward.
    const lastAsst = [...m].reverse().find((x) => x.role === 'assistant') as AsstMsg | undefined;
    trackTaskFinished(sid, turnIndexOf(m), {
      ...factsRef.current(),
      status: lastAsst?.status === 'done' ? 'completed' : (lastAsst?.status || 'failed'),
      produced_files: !!lastAsst?.files?.length,
      file_count: lastAsst?.files?.length ?? 0,
    });
    _busSuppress.delete(sid);
    _gapped.delete(sid);                                   // the record's whole answer is in place now
    setConvState(convKeyRef.current, (cur) => ({ msgs: keepUnrecordedTail(carryClocks(m, cur.msgs), cur.msgs), prevId: lastResponseId, firstTurn: false, loaded: true, busy: false }));
    return 'settled';
  }
  const settleRef = useRef(settleFromRecord);
  settleRef.current = settleFromRecord;
  /** settleFromRecord at each of `waits` (ms from now) until one settles, while the turn is still
   *  busy here; a failed read is the next one's to try. Then it is the feeds' again. */
  function settleSoon(waits: readonly number[]): void {
    const sid = sessionIdRef.current ?? sidRef.current;
    if (!sid) return;
    void (async () => {
      let at = 0;
      for (const w of waits) {
        if (w > at) { await new Promise((r) => setTimeout(r, w - at)); at = w; }
        if (!mounted.current || !getConvState(convKeyRef.current).busy) return;
        try {
          const r = await settleRef.current(sid);
          if (r === 'settled' || r === 'skip') return;
        } catch { /* the record could not be read: the next read, or the next word from a feed */ }
      }
    })();
  }
  const settleSoonRef = useRef(settleSoon);
  settleSoonRef.current = settleSoon;
  // While busy, this conversation is one the feeds settle (see _settlers): a reconnect of the
  // setup's feed, or the workspace feed's end frame for its task, has it read its record.
  useEffect(() => {
    if (!busy) return;
    return addSettler({ harness: harnessId, sid: () => sessionIdRef.current ?? sidRef.current, settle: (w) => settleSoonRef.current(w) });
  }, [busy, harnessId]);

  // The settled read. A turn that settled on the SSE path holds only what was streamed; what it
  // took and cost is written by the gateway at settle, a moment after the terminal event. One
  // read (and one retry, since the persist can trail the event by a couple of seconds) folds
  // those figures into the last answer, so the per-turn line appears without a reload.
  // The record is final when it says when the turn ended (completed_at) or what it took (elapsed):
  // the gateway writes either with the turn's produced files, and a gateway that keeps no elapsed
  // still says completed_at. Waiting for elapsed alone never folded the files there (#451): a turn
  // settled from a record read mid-write kept no file card until a reload.
  const settledRead = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (busy) return;
    const sid = sessionId ?? sidRef.current;
    if (!sid) return;
    const cur = getConvState(convKeyRef.current);
    const idx = turnIndexOf(cur.msgs);
    const last = [...cur.msgs].reverse().find((x) => x.role === 'assistant') as AsstMsg | undefined;
    if (!last || last.status === 'running' || last.elapsed != null) return;
    const key = `${sid}#${idx}`;
    if (settledRead.current.has(key)) return;
    settledRead.current.add(key);
    let stop = false;
    const attempt = async (left: number) => {
      if (stop) return;
      try {
        const { turns } = await loadSessionTurns(sid);
        // a record that does not hold this answer's turn yet ends on the previous turn, whose end and
        // files are not this one's
        const asked = getConvState(convKeyRef.current).msgs.filter((x) => x.role === 'assistant').length;
        const t = turns.length >= asked ? turns[turns.length - 1] : undefined;
        if (t && (typeof t.elapsed === 'number' || typeof t.completed_at === 'number')) {
          // a turn whose own stream ended before it did (_gapped): the record's whole answer, when the
          // record holds just the turns this thread does (nothing unrecorded after it)
          const theirs = msgsFromTurns(turns).msgs;
          const gapped = _gapped.delete(sid), followed = _followed.delete(sid);
          setConvState(convKeyRef.current, (st) => {
            const answers = (ms: Msg[]) => ms.filter((x): x is AsstMsg => x.role === 'assistant');
            const [rec, own] = [answers(theirs), answers(st.msgs)];
            // followed to its end, and yet the record holds more of it: the record's
            const more = followed && rec.length > 0 && own.length > 0 && drawn(rec[rec.length - 1]) > drawn(own[own.length - 1]);
            if ((gapped || more) && rec.length === own.length) return { msgs: carryClocks(theirs, st.msgs) };
            const out = st.msgs.slice();
            for (let i = out.length - 1; i >= 0; i--) {
              if (out[i].role === 'assistant') {
                // the record's files too: the stream's citations are one channel, and an answer whose
                // stream missed them (a drop, a late collection) still shows every file it made
                const a = out[i] as AsstMsg;
                const files = (t.files || []).reduce((acc: RespFile[], f) => withFile(acc, f), a.files || []);
                out[i] = { ...a, files, elapsed: typeof t.elapsed === 'number' ? t.elapsed : undefined };
                break;
              }
            }
            return { msgs: out };
          });
          return;
        }
      } catch { /* transient; the retry below */ }
      // Growing gaps, about 85s in all: the persist trails the terminal event by seconds when the
      // settle collects produced files, and by much longer when the gateway is busy (an arena
      // finishing six columns at once). Stops on the first read that carries the figures.
      if (left > 0) setTimeout(() => void attempt(left - 1), Math.min(30000, Math.round(4000 * Math.pow(1.5, 6 - left))));
    };
    const t0 = setTimeout(() => void attempt(6), 2500);
    return () => { stop = true; clearTimeout(t0); };
  }, [busy, sessionId, boundSid]); // eslint-disable-line react-hooks/exhaustive-deps
  /**
   * Resolves as soon as the server has taken the turn (true), or when it refused or never took
   * it (false). The answer keeps streaming after that: `busy` holds until it lands. A view that
   * waited for the whole stream here held its composer text and its title for a minute or more.
   */
  /** `opts.input`: the request's whole input, when the caller builds it (a recorded demo's fork,
   *  start/fork.ts: the recorded turn as earlier messages, then this message); the thread shows the
   *  text and attachments as usual. `opts.branchFrom`: this message starts a new session from that
   *  response (setup/branch.ts). The conversation holds no session yet, so nothing else names one. */
  async function send(rawText: string, attach: { name: string; dataUri: string }[] = [], opts: { input?: unknown[]; branchFrom?: string } = {}): Promise<boolean> {
    const text = (rawText || '').trim();
    // `busy` is React state, so three clicks landing in one tick all read it as false and all
    // three stream into the same assistant message: the server runs the turn once, but the
    // reader watches the answer arrive three times over. The latch is a ref because it has to
    // flip now, not at the next render.
    if ((!text && attach.length === 0) || busy || sendingRef.current || !target.backend) return false;
    // a task whose record could not be read: what this message would follow is not known (Try again)
    if (loadFailedRef.current && sessionId) return false;
    sendingRef.current = true;
    const sent = attach;
    // OpenAI Responses input: a string, or a user MESSAGE whose content is text + file parts.
    // (The gateway parses {role,content:[…]}, a bare content-part array reads as empty input.)
    const input_payload: string | unknown[] = opts.input ? opts.input : sent.length
      ? [{ role: 'user', content: [
          ...(text ? [{ type: 'input_text', text }] : []),
          ...sent.map((f) => ({ type: 'input_file', filename: f.name, file_data: f.dataUri })),
        ] }]
      : text;
    const wasFirstTurn = firstTurn;
    const startedAt = performance.now();
    let reported = false;                       // task_started fires on the FIRST session id only
    setBusy(true);
    setAnswerFailed(null);
    onSendStart?.();
    setMsgs((m) => [...m, { role: 'user', text, attachments: sent.map((f) => ({ name: f.name, dataUri: f.dataUri })) },
      { role: 'assistant', blocks: [], files: [], status: 'running', clock: newTurn({ startedAt: Date.now() }) }]);
    // NEW task (no session yet): surface it in Recents IMMEDIATELY via an optimistic entry, the
    // durable card takes seconds (session allocation + first trace write). onRan() re-renders the
    // panel now; the entry swaps for the real card as soon as the server list carries this session.
    // (a branch is named after its first message, the first one it brought with it, as the server names it)
    const named = opts.branchFrom ? msgs.find((x): x is UserMsg => x.role === 'user')?.text : '';
    const pendId = !sessionId ? addPendingCard(harnessId, (named || text || sent[0]?.name || 'New task').split('\n')[0].slice(0, 120)) : null;
    // A follow-up has a card already; its record turns "running" as the turn starts, so the
    // panel re-reads now too and the task rises to the top of its harness while it runs.
    onRan();
    // This tab renders the turn via its own POST stream below; tell the broadcast bus to NOT also
    // apply deltas to this same session (convKey === sid) to avoid double-rendering. Other tabs /
    // other conversations still get it live from the bus.
    const knownSid = sessionId ?? sidRef.current;
    if (knownSid) _busSuppress.add(knownSid);
    let started = false;                        // the server accepted the turn (its first event arrived)
    let settle: (took: boolean) => void = () => {};
    const accepted = new Promise<boolean>((r) => { settle = r; });
    const mine = { stop: false };
    firstSend.current = knownSid ? null : mine;
    const run = async () => {
    try {
      const id = await streamResponse(
        // No `instructions`: the harness's configured Agent Instructions are written into the
        // workspace as AGENTS.md/CLAUDE.md (server-side, from the saved harness), so the model keeps
        // its default system prompt rather than having instructions prepended to the first message.
        // sessionHint: continuity fallback, the gateway continues this session even if prevId was
        // lost client-side (interrupted stream), instead of forking a new one.
        { input: input_payload, backend: target.backend, model: target.model || undefined,
          previousResponseId: opts.branchFrom || prevId, ...(opts.branchFrom ? { branch: true } : {}),
          sessionHint: knownSid, harnessId, harnessName: target.name, extraHeaders: extraHeaders?.() || {} },
        { onEvent: (ev) => updateLast((a) => { a.clock = reduceTurn(a.clock || newTurn(), ev as { type: string }, Date.now()); }),
          onCreated: (rid) => { settle(true); setPrevId(rid); },
          onSession: (sid) => {
            started = true;
            settle(true);
            if (!reported && sid) {
              reported = true;
              _turnStart.set(sid, startedAt);
              // Fired on session allocation, not on POST dispatch: a request that dies before it
              // gets a session never became a task.
              track('task_started', { ...taskFacts(), is_first_turn: wasFirstTurn,
                                      has_attachments: sent.length > 0, attachment_count: sent.length });
            }
            if (pendId) setPendingSid(pendId, sid);
            // First turn of a new conversation: rebind the conv store to the real session id so all
            // future writes (this stream, the bus, follow-up turns) land on ONE key.
            if (!sessionId && !sidRef.current && sid) {
              convStore.seed(sid, { ...getConvState(convKeyRef.current) });
              _busSuppress.add(sid);
              sidRef.current = sid;
              setBoundSid(sid);
              if (mine.stop) setStoppingIn(sid);
            }
            if (sid && firstSend.current === mine) firstSend.current = null;
            if (sid && mine.stop) { mine.stop = false; cancelTask(sid); }
            onSession?.(sid);
          },
          onReasoningDelta: (d) => updateLast((a) => { a.blocks = addReasoning(a.blocks, d); }),
          onToolCall: (name, args, callId) => updateLast((a) => { a.blocks = addStep(a.blocks, { name, args, callId }); }),
          onToolResult: (callId, output) => updateLast((a) => { a.blocks = addResult(a.blocks, callId, output); }),
          onTextDelta: (d) => updateLast((a) => { a.blocks = addText(a.blocks, d); }),
          onFile: (f) => updateLast((a) => { a.files = withFile(a.files, f); }),
          onError: (msg) => updateLast((a) => { a.blocks = withError(a.blocks, msg); }),
          onDone: (status, response) => {
            // why an incomplete turn stopped (max_steps | timeout | interrupted) and the server's
            // sentence ride on the terminal event's response object, the same fields the stored
            // record carries
            const inc = (response as { incomplete_details?: { reason?: string; detail?: string } } | undefined)?.incomplete_details;
            updateLast((a) => {
              a.status = status === 'completed' ? 'done'
                : (['failed', 'cancelled', 'incomplete'].includes(status) ? status as AsstMsg['status'] : 'failed');
              if (status === 'incomplete' && inc?.reason) a.incompleteReason = inc.reason;
              if (status === 'incomplete' && inc?.detail) a.incompleteDetail = inc.detail;
              if (status === 'incomplete') a.inputRequest = inputRequestOf(response);
            });
            const sk = sessionId ?? sidRef.current;
            const ms = getConvState(convKeyRef.current).msgs;
            const lastA = [...ms].reverse().find((x) => x.role === 'assistant') as AsstMsg | undefined;
            if (sk) trackTaskFinished(sk, turnIndexOf(ms), {
              ...taskFacts(),
              status: ['completed', 'failed', 'cancelled', 'incomplete'].includes(status) ? status : 'failed',
              produced_files: !!lastA?.files?.length,
              file_count: lastA?.files?.length ?? 0,
            });
          } },
      );
      if (id) setPrevId(id); setFirstTurn(false);
    } catch (e) {
      // The server answered with a status (a refusal, a cap, an error), or the turn never started:
      // the message stays on screen with what happened. Only a stream that dropped AFTER the turn
      // started is left running for the auto-reconnecting bus, because the turn is still live
      // server-side and painting it failed would strand the user. A refused follow-up used to be
      // mistaken for a dropped stream, left "running", and then reconciled away by the server's
      // turns, which never held it: the message vanished without a word.
      const st = (e as { status?: unknown })?.status;
      const code = String((e as { code?: unknown })?.code || '');
      const answered = typeof st === 'number';
      settle(false);
      // the question had closed meanwhile: the answer was not taken, so it leaves the thread, and the card says why
      const closed = answerRefusal(opts.input, st, code);
      if (closed) {
        setMsgs((m) => m.slice(0, -2).map((x, i, xs) => (i === xs.length - 1 && x.role === 'assistant' && x.inputRequest
          ? { ...x, inputRequest: { ...x.inputRequest, closed } } : x)));
        return;
      }
      if (answered || !started) {
        track('task_blocked', {
          reason: code === 'one_at_a_time' || st === 429 ? 'rate_limited'
            : answered ? 'other' : 'transport',
          ...taskFacts(),
        });
        if (pendId) dropPending(pendId);
        const said = e instanceof Error ? e.message : String(e);
        const detail = branchRefusal(opts.branchFrom, st, code, said) || said;
        const answering = (opts.input?.[0] as { type?: string; input_request_id?: string } | undefined);
        if (answering?.type === 'input_response') {
          // the question stands: the answer leaves the thread and the card has it back, to send again under the same id. One
          // that had arrived after all is refused as closed then (answerRefusal), never taken twice.
          setMsgs((m) => m.slice(0, -2));
          setAnswerFailed({ id: String(answering.input_request_id || ''), param: String((e as { param?: unknown })?.param || ''),
            message: !answered ? 'Not sent. Check your connection and try again.'
              : detail.startsWith('responses failed:') ? 'Your answer could not be sent. Try again.' : detail });
          return;
        }
        if ((sessionId ?? sidRef.current) && answered && code === 'session_busy') {
          // the task was already at work (on a message from another tab, or over the API): the server kept nothing of
          // this one, so it leaves the thread for the composer, to send when the task has finished
          setMsgs((m) => m.slice(0, -2));
          onRefused?.(text, sent.map((f) => ({ name: f.name, dataUri: f.dataUri })), detail);
          return;
        }
        if (!(sessionId ?? sidRef.current)) onRefused?.(text, sent.map((f) => ({ name: f.name, dataUri: f.dataUri })));
        updateLast((a) => { a.blocks = withText(a.blocks, answered ? `\n\nError: ${detail}` : '\n\nNot sent. Check your connection and try again.'); a.status = 'failed'; });
      }
    } finally {
      sendingRef.current = false;
      if (firstSend.current === mine) firstSend.current = null;
      const sk = sessionId ?? sidRef.current;
      // If the stream ended (returned, threw, or went silent past its deadline) but no terminal event
      // set the assistant status, the turn may still be live server-side (transport drop OR a clean
      // drain-close mid-turn), or it ended and its end was lost with the stream. Hand it to the
      // broadcast bus, which reconnects, by releasing suppression, KEEP the working state, and read
      // the record now (and again at 1, 2 and 4 s while it has not caught up): an ended turn settles
      // from it at once; a running one is the feeds' to end (their end frames, or a reconnect, read
      // it again).
      const ms = getConvState(convKeyRef.current).msgs;
      const lastA = ms[ms.length - 1];
      const stillRunning = !!lastA && lastA.role === 'assistant' && (lastA as AsstMsg).status === 'running';
      if (sk && stillRunning) {
        _busSuppress.delete(sk);            // bus renders the remainder; keep busy=true (composer stays disabled)
        _gapped.add(sk);
        settleSoon(SETTLE_NOW);
      } else {
        if (sk) _busSuppress.delete(sk);
        setBusy(false);
      }
      onRan();
      settle(started);
    }
    };
    void run();
    return accepted;
  }

  /** Cancel the running turn, settling from the server verdict as well as the bus event. */
  function stop() {
    if (stopping) return;
    const sid = sessionId ?? sidRef.current;
    if (!sid) {
      // sent, and its task has no id to stop it by yet
      if (firstSend.current) { firstSend.current.stop = true; setStoppingIn(convKeyRef.current); }
      return;
    }
    setStoppingIn(convKeyRef.current);
    cancelTask(sid);
  }
  function cancelTask(sid: string) {
    const here = () => (sessionIdRef.current ?? sidRef.current) === sid;   // not another task opened here meanwhile
    void cancelSession(sid).then((r) => {
      if (!here()) return;
      const terminal = ['cancelled', 'failed', 'error', 'done', 'completed', 'incomplete', 'max_turns', 'timeout'];
      if (r.cancelled || terminal.includes(r.status)) {
        updateLast((a) => { a.status = 'cancelled'; if (a.clock && a.clock.status === 'running') a.clock = finish(a.clock, 'cancelled', Date.now()); });
        setBusy(false);
      } else {
        setStoppingIn(null);   // cancel did not land, let the user retry
      }
    }).catch(() => { if (here()) setStoppingIn(null); });
  }

  /** A recorded run played into this conversation as if it streamed now (start/replay.ts): the
   *  request, then each recorded event at its own offset from it, folded by the same handlers a live
   *  turn's stream goes through, so it reads the same. Nothing is sent: no task is made and nothing
   *  is spent. The run's own response and task are not taken (they belong to the recording), and
   *  each file it made is shown as `fileOf` maps it (the recording's own copy; null leaves it out).
   *  Ends at its terminal event, or at `endAt` ms when the recording has none. Answers a cancel. */
  function replay(text: string, events: { t: number; ev: Record<string, unknown> }[], fileOf: (f: RespFile) => RespFile | null, endAt = 0): () => void {
    if (busy || sendingRef.current) return () => {};
    const timers: ReturnType<typeof setTimeout>[] = [];
    let over = false;
    const t0 = Date.now();
    setBusy(true);
    onSendStart?.();
    setMsgs((m) => [...m, { role: 'user', text }, { role: 'assistant', blocks: [], files: [], status: 'running', clock: newTurn({ startedAt: t0 }) }]);
    const end = (status: AsstMsg['status']) => {
      if (over) return;
      over = true;
      updateLast((a) => { if (a.status === 'running') a.status = status; if (a.clock && a.clock.status === 'running') a.clock = finish(a.clock, status === 'done' ? 'completed' : status, Date.now()); });
      setBusy(false);
    };
    const d = createResponsesDispatcher({
      onReasoningDelta: (x: string) => updateLast((a) => { a.blocks = addReasoning(a.blocks, x); }),
      onToolCall: (name: string, args: string, callId: string) => updateLast((a) => { a.blocks = addStep(a.blocks, { name, args, callId }); }),
      onToolResult: (callId: string, output: string) => updateLast((a) => { a.blocks = addResult(a.blocks, callId, output); }),
      onTextDelta: (x: string) => updateLast((a) => { a.blocks = addText(a.blocks, x); }),
      onFile: (f: RespFile) => { const g = fileOf(f); if (g) updateLast((a) => { a.files = withFile(a.files, g); }); },
      onError: (msg: string) => updateLast((a) => { a.blocks = withError(a.blocks, msg); }),
      onDone: (status: string) => end(status === 'completed' ? 'done' : (['failed', 'cancelled', 'incomplete'].includes(status) ? status as AsstMsg['status'] : 'failed')),
    });
    // the events due at the same moment fold together, in their order (one render for them)
    const at = new Map<number, Record<string, unknown>[]>();
    for (const { t, ev } of events) { const k = Math.max(0, Math.round(t)); at.set(k, [...(at.get(k) || []), ev]); }
    let last = 0;
    for (const [t, evs] of [...at.entries()].sort((a, b) => a[0] - b[0])) {
      last = Math.max(last, t);
      timers.push(setTimeout(() => {
        if (over) return;
        for (const ev of evs) {
          if (over) return;
          updateLast((a) => { a.clock = reduceTurn(a.clock || newTurn(), ev as { type: string }, Date.now()); });
          d.dispatch(ev as Parameters<typeof d.dispatch>[0]);
        }
      }, t));
    }
    timers.push(setTimeout(() => end('done'), Math.max(endAt, last) + 400));
    return () => { timers.forEach(clearTimeout); if (!over) end('cancelled'); };
  }

  /** A task made for this conversation outside send (a voice call placed on a new task, call/voiceCall.ts): from
   *  here the conversation is that task's, under its key, as a first turn's session rebinds it. */
  function adopt(sid: string) {
    if (!sid || sessionId || sidRef.current) return;
    convStore.seed(sid, { ...getConvState(convKeyRef.current), loaded: true });
    sidRef.current = sid;
    setBoundSid(sid);
  }

  return { msgs, busy, loading, stopping, prevId, firstTurn,
           /** the task's record has been read (or it is a new task): false while it is opening and after a read
            *  that failed. A task read and found to hold no message is loaded, and is not still opening. */
           loaded: conv.loaded,
           /** the task's record could not be read on open; `reload` reads it again */
           loadFailed, reload: () => setLoadTry((n) => n + 1),

           liveSessionId: sessionId ?? sidRef.current, convKey,
           /** an answer to a question that did not go through: whose, and why */
           answerFailed,
           send, stop, replay, setMsgs, updateLast, adopt };
}
