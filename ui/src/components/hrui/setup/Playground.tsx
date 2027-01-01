'use client';
// The open task's conversation on a setup's Tasks tab (docs/uxuidesign/console-91: newPane, taskPane,
// leanComposer, pgOpts in the composer's bar, threadHtml): test the saved setup the way your app
// would call it. A test is a task: New task starts one, and every task of the setup takes follow-ups,
// whoever sent it. Its turns run through the one conversation machine (useConversationTurn), so
// sending, streaming, stopping and settling behave the same everywhere.
//
// The model can change inside a test: each message goes out with the model chosen at that moment
// (the request's `model`), and the next turn of the same task runs on it. The service keeps every
// model a task has run; the one switch it refuses is Codex running a -codex model in a task another
// model family has already used (its tools are not available there), and the picker says so for
// those models instead of letting the send fail. Each reply ends in one quiet line: the model when it
// is not the setup's own, how it ended and how long it took (when the record kept it), then three small
// actions (Richard 10-18): copy the reply as Markdown, copy its ID, and copy a request your own app can
// send to carry on the conversation from that reply. The conversation scrolls in its own column, the
// composer pinned at its foot. Where the server branches sessions, a reply its turn says can be branched
// has a fourth action, Branch: a new conversation with this one up to that reply, whose first message
// makes the branch (branch.ts). A call's reply is branched the same way; on a Realtime setup the branch's first call
// makes it, and the call starts from what was said up to that reply.
//
// A new setup's first task (start/build.ts) starts with its save card (start/Assembly), and its first
// request, the one the build wrote as an end user would send it, waits in the box until the person
// sends it; nothing is sent for them. A setup saved from a demo's recorded run (start/replay.ts) has
// that run as its first task: its request sent as it was recorded plays it here through the same
// handlers a live turn goes through, sends nothing and spends nothing, says Recorded on its reply with
// the time it took when it ran, and is read, not continued (opened from the list, it is drawn whole).
// Under it, where the server takes earlier messages as a new task's history (start/fork.ts), the box
// takes a message that goes on as a task of your own; anywhere else a bar says it is a recorded task,
// with Follow up (a new task of yours, run live).
//
// A Realtime setup is talked to by voice (Richard 11-30): its task has no message box. In the composer's place is the
// call bar (call/CallBar.tsx), the text composer's box with a call button where send is. A new task's first call makes
// the task; a call in an open task goes on in it. Each call picks its realtime model as each typed message does (Richard
// 12-01): the same picker sits at the bar's left, on the task's last call's model (else the setup's own), and the call
// is placed on the model chosen. What is said fills the conversation as it is said, the same turns a text task draws
// (lib/conversation callFeed), each reply's line naming its model as a text reply's does, and once the call is over
// the task is read again from its record, which is what a reload shows.
//
// Each call also speaks in a voice of its model's (Richard 12-01), and the voice cascades from the model: the picker's
// one menu has the model, then the chosen model's voices (one control, not a second loose dropdown: most people keep
// the default), and the pill names both ("gemini-3.8-live · Kore"). A new task starts on the setup's own voice for its
// model, an open task on its last call's voice; a model chosen that does not have the voice puts the call back on that
// model's default, as Settings does. Nothing is offered before the server's catalog lists the model's voices.
//
// A voice model that only speaks and listens (GPT-Live) thinks and runs its tools with the setup's brain model, offered
// in the same menu between the model and the voice. A call names none, so one chosen here is saved on the setup, and a
// setup with none is given the one shown when its call is placed. A call refused for want of one says the service's
// words in the bar's error place, with the way to Settings there.
//
// The page's bar and its Agent stack name the open task's model, text or voice alike: its latest turn's, or the call's
// on now, as its replies' lines name them (onModel), and the setup's own until the task has run one.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { callFeed, isInternalOutput, readCallRecord, useConversationTurn, useHarnessBus, type AsstMsg, type CallFeed, type ChatTarget } from '@/lib/conversation';
import { replyMarkdown } from './replyMd';
import { loadSessionOrigin, loadSessionTurns } from '@/lib/chat';
import { NeedsKeyRows, needsKeyLine } from '../NeedsKey';
import { getCustom, isVoiceBase, modelAvailability, modelBrains, modelRunsOn, modelsNeeding, modelTakesBrain, modelVoices, saveCustom, oobById, oobDefaultModel, oobModels, useModelCatalogRead, voiceFor } from '@/lib/harness';
import { providerName } from '@/lib/providers';
import { toast } from '../toast';
import { Skel, SkLine, SkThread } from '../Skel';
import type { SetupRow } from '../setups';
import { API_BASE } from '../start/prompts';
import type { FirstTest } from '../start/check';
import { Assembly, RecordCard, withRecord } from '../start/Assembly';
import { NextBar } from '../start/NextBar';
import { noteFirstSid, retryBuild, useBuildOf } from '../start/build';
import { recordedFile, replaySpeed, type RecordedRun } from '../start/replay';
import { forkFiles, forkInput, forkOffered, importedFirst, inputHistory, noteFork } from '../start/fork';
import { AgentConversation, AgentComposer } from 'reifyui/agent-chat';
import { keepEnd } from './keepEnd';
import { AgentTurns, harnessMark } from './AgentTurns';
import { InputRequestCard, requestExpired, type Entered } from './InputRequestCard';
import { FileCards, filesOf, linkedFile, type OpenFile } from './TurnFiles';
import { workingNow } from './stackLive';
import { doneLabel } from './fmt';
import { Md } from './TaskThread';
import Link from 'next/link';
import { failedLine, recalledAtStartOf, recordHref, rememberedOf, type Remembered } from '@/lib/memories';
import { recalledIn, recalledLine, recalledTitle } from './memorySteps';
import { useAgentMemory } from '../memories/AgentMemory';
import { useMemoryEvents } from '../memories/editor/useMemoryEvents';
import { branchableTurns, branchMsgs, importedTurnCount, sessionBranching, type BranchDraft } from './branch';
import { BRANCH_ICON, BranchMark } from './BranchMark';
import { turnModelOf } from './turnModel';
import { CallBar, StartCallButton, callNotice, callShowing, useVoiceCall } from '../call/CallBar';
import { inCall } from '../call/callState';
import { noMicHere, useVoiceCalls } from '../call/voiceCall';
import { setupHref } from '../ext/shared';
const MAX_FILE = 25 * 1024 * 1024;

/** Where a setup's brain model is chosen: its Settings, on the Agent harness layer (the model, its voice and brain). */
const brainHref = (id: string) => `${setupHref(id)}&layer=harness`;

/** The voice a task's last call spoke in, as its turns' records say (each spoken exchange names it); '' for none. */
function voiceOfTurns(turns: unknown[]): string {
  const t = [...turns].reverse().find((x) => (x as { realtime?: boolean; voice?: unknown }).realtime && (x as { voice?: unknown }).voice);
  return t ? String((t as { voice: unknown }).voice) : '';
}

/** What memory did in each turn, as the turns' records say: what it kept (or that keeping it failed), and how many
 *  things the platform recalled for it as it began. */
interface TurnMemory { kept: Remembered | null; atStart: number }
/** The provider of the key each turn ran through, as its record says; '' where it doesn't. */
const ranOnOfTurns = (turns: unknown[]): string[] => turns.map((t) => String((t as { ran_on?: { provider?: string } | null }).ran_on?.provider || ''));
const memoryOfTurns = (turns: unknown[]): TurnMemory[] => turns.map((t) => ({ kept: rememberedOf(t), atStart: recalledAtStartOf(t) }));
const ACCEPT = 'image/jpeg,image/png,image/webp,image/gif,application/pdf,text/plain,text/markdown,text/csv,application/json,.md,.csv,.txt,.json,.pdf';

const CHEV = <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.4} aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>;
const CHECK = <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.6} aria-hidden="true"><path d="M5 12l5 5L20 7" /></svg>;
const COPY = <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V5a2 2 0 0 1 2-2h8" /></svg>;
const HASH = <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" aria-hidden="true"><path d="M4 9h16M4 15h16M10 3L8 21M16 3l-2 18" /></svg>;
const CODE = <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 4l-3 16" /></svg>;
/** where the next message goes in a copied request: plainly a placeholder, never sent as it is by mistake */
const NEXT_MSG = '<your next message>';


type Attach = { name: string; dataUri: string; size: number };

function readFile(f: File): Promise<Attach> {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res({ name: f.name, dataUri: String(r.result || ''), size: f.size });
    r.onerror = () => rej(r.error);
    r.readAsDataURL(f);
  });
}

/** The workspace a setup is in when it is not the console's: its name ('' for one the person cannot open), and
 *  what switches the console to it (none where it cannot). */
export interface Away { name: string; switchTo?: () => void }
/** Where a setup in another workspace is, and what to do: "This harness is in the Default Workspace. Switch to it to
 *  call." (a workspace's name that says workspace is not said twice). */
export function awayWords(name: string, voice: boolean): string {
  if (!name) return 'This harness is in a workspace you can’t open.';
  const where = /\bworkspace$/i.test(name.trim()) ? name.trim() : `${name.trim()} workspace`;
  return `This harness is in the ${where}. Switch to it to ${voice ? 'call' : 'run tasks'}.`;
}

/** One test: the composer, then its thread once sent. A new test mounts a fresh one. */
function Test({ r, model, brainReady, callVoice = '', voiceShown = '', defaultModel, headerValues, onRan, onCallOver, onBorn, pgOpts, first, resume, onSeen, onPreview, previewKey, onLive, taskTitle, top, hold, recording, instant, onFollowUp, onReplay, setupFirst, memoryId = '', branch, onBranch, taskHref, onCallModel, onModel, away }: {
  r: SetupRow; model: string; defaultModel: string; headerValues: Record<string, string>;
  /** the voice chosen for the next call ('' : the setup's own for its model, else the model's default, server side),
   *  and the one that is, as the picker names it, said in the bar until placing the call answers with its own */
  callVoice?: string; voiceShown?: string;
  /** saves the brain model shown, where the setup has another or none, before a call is placed */
  brainReady?: () => Promise<void>;
  /** a voice setup's call was placed on this model, in this voice: the picker shows them from then on (one left on
   *  the default, too) */
  onCallModel?: (model: string, voice?: string) => void;
  /** the setup is in another workspace than the console's (the page's link was opened there): said in the composer's place */
  away?: Away | null;
  /** the model of this task's latest turn or call, as its replies' lines name it ('' before it has run one) */
  onModel?: (model: string) => void;
  /** the agent's own memory (0.40), where what a turn remembered is kept: its records are linked from the turn */
  memoryId?: string;
  /** the open task's title, as its bar shows it (a reply's Download all names its zip after it) */
  taskTitle?: string;
  onRan: () => void; onCallOver?: (sid: string) => void; onBorn: (sid: string) => void;
  /** the model (and headers) picker, drawn in the composer's bar */
  pgOpts: () => React.ReactNode;
  /** what the new task's box starts with: the first test New setup handed over */
  first: FirstTest | null;
  /** a past test to continue (its session), else a new one */
  resume: string | null;
  /** open a produced file in the preview beside the conversation (every file of the test, the one clicked) */
  onPreview: (files: OpenFile[], key: string) => void;
  previewKey: string | null;
  /** the models this test has run, oldest first (from its record when continued, then each send), and the voice its
   *  last call spoke in, from its record ('' : none) */
  onSeen: (models: string[], resumed: boolean, lastVoice?: string) => void;
  /** the bricks this test's turn is working through now (null when none runs), for the Agent stack */
  onLive?: (working: string[] | null) => void;
  /** the save card at the top of a new setup's first task (start/Assembly): the conversation shows
   *  from the start, before anything is sent */
  top?: React.ReactNode;
  /** the setup is still being saved: its first test waits (start/build.ts) */
  hold?: boolean;
  /** an unchanged demo's recorded first run (start/replay.ts): its request, sent as it was recorded,
   *  plays it back instead of running live */
  recording?: RecordedRun | null;
  /** the recorded run is shown whole at once (opened from the list), not played */
  instant?: boolean;
  /** a recorded task's Follow up: a new task of yours, run live */
  onFollowUp?: () => void;
  /** a recorded run is playing here (true) or has ended (false): its row and head show it running */
  onReplay?: (playing: boolean) => void;
  /** this is the setup's first task (its recorded first run, or the first test New setup handed over in
   *  this tab, reopened): once it has finished, it ends in the Next bar */
  setupFirst?: boolean;
  /** this is a branch not sent yet: what it starts with, and the reply its first message branches from */
  branch?: BranchDraft | null;
  /** a reply's Branch action: the page opens the new conversation */
  onBranch?: (b: BranchDraft) => void;
  /** the address of one of this setup's tasks (the page's own) */
  taskHref?: (sid: string) => string;
}) {
  const oob = oobById(r.h.base);
  const [sid, setSid] = useState<string | null>(resume);
  // the model each turn ran on, in order: read from a continued test's record, then each message sent
  const [turnModels, setTurnModels] = useState<string[]>(() => branch?.models ?? []);
  // each turn's response ID, as the record has it (read with the record, and again as a turn ends)
  const [turnIds, setTurnIds] = useState<string[]>([]);
  // what each turn remembered, as its record says once the task's memory has kept it (0.40: `memory` on the turn)
  const [turnMem, setTurnMem] = useState<TurnMemory[]>([]);
  const [turnRanOn, setTurnRanOn] = useState<string[]>([]);
  // which turns a new task can be branched from, as the record says (the server's own test)
  const [turnBranch, setTurnBranch] = useState<boolean[]>([]);
  const seenRef = useRef(onSeen);
  seenRef.current = onSeen;
  const fromRecord = useRef(false);
  // the voice the task's last call spoke in, as its record says (each call's turns name it)
  const lastVoice = useRef('');
  useEffect(() => {
    if (!resume) return;
    let alive = true, t: ReturnType<typeof setTimeout> | undefined;
    // a read that fails says nothing of the turns: read again, 2 s, 4 s, ... (the next message needs no
    // answer from it: one sent with no model goes on with the task's last model, server side)
    const read = (n: number) => loadSessionTurns(resume).then(({ turns }) => {
      if (!alive) return;
      fromRecord.current = true;
      lastVoice.current = voiceOfTurns(turns);
      setTurnModels(turns.map(turnModelOf));
      setTurnIds(turns.map((x) => String(x.id || '')));
      setTurnMem(memoryOfTurns(turns));
      setTurnRanOn(ranOnOfTurns(turns));
      setTurnBranch(branchableTurns(turns));
    }).catch(() => { if (alive) t = setTimeout(() => void read(n + 1), Math.min(30_000, 2000 * 2 ** n)); });
    void read(0);
    return () => { alive = false; if (t) clearTimeout(t); };
  }, [resume]);
  // the page hears which models this test has run (the picker's Codex rule reads them)
  useEffect(() => { seenRef.current(turnModels, fromRecord.current, lastVoice.current); fromRecord.current = false; }, [turnModels]);
  const [input, setInput] = useState(() => first?.input || '');
  const [att, setAtt] = useState<Attach | null>(null);
  const ta = useRef<HTMLTextAreaElement | null>(null);
  // this conversation is a recorded run, played back (whole at once, or in proportion as it ran): it
  // is read, not continued
  const [replayed, setReplayed] = useState(false);
  const [whole, setWhole] = useState(false);
  // written to, a recorded run goes on as a task of your own (start/fork.ts): from then on it is live
  const [forked, setForked] = useState(false);
  const forking = useRef(false);
  // offered only where the server says it takes input history, and no fork here read back half
  const [offerFork, setOfferFork] = useState(false);
  useEffect(() => {
    if (!recording) return;
    let alive = true;
    void inputHistory().then((ok) => { if (alive) setOfferFork(ok && forkOffered()); });
    return () => { alive = false; };
  }, [recording]);
  const recorded = replayed && !forked;
  // (a base the console does not know goes by its own name: the server answers a message on it, and says why it can't run)
  const target: ChatTarget = { name: r.h.name, backend: oob?.backend ?? r.h.base, model, baseId: oob?.id, runtime: oob?.name, defaultModel };
  const conv = useConversationTurn({
    harnessId: r.h.id, sessionId: resume, target, onRan,
    onSession: (s) => { setSid(s); onBorn(s); },
    onRefused: (text, files, why) => {
      // what was typed meanwhile stays, after it
      setInput((now) => (now.trim() ? `${text}\n\n${now}` : text)); setAtt((now) => (files[0] ? { ...files[0], size: 0 } : now));
      if (why) toast(why);
    },
    onSendStart: () => { setInput(''); setAtt(null); },
    extraHeaders: () => headerValues,
  });
  // A Realtime setup's calls (call/CallBar.tsx): one at a time, in this task, or making it when it is new. Its turns
  // fold into this conversation as they are said; once it is over, the task is read again from its record.
  const voice = isVoiceBase(r.h.base);
  const callsOn = useVoiceCalls();
  // the model a call is placed on: the one chosen, or with "Same model" the task's last one (a call names none only
  // where the task has had none, and then runs on the setup's own, as a text task's first message does)
  const callModel = () => model || [...turnModels].reverse().find(Boolean) || '';
  // the model the call on now (or just over) runs on, as placing it answered: its turns' lines say it until the
  // record is read again
  const [liveModel, setLiveModel] = useState('');
  const feed = useRef<CallFeed | null>(null);
  const here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; feed.current?.end(); feed.current = null; }; }, []);
  const call = useVoiceCall({
    harnessId: r.h.id,
    sid: () => sid || conv.liveSessionId || null,
    // a branch not made yet is made by its first call, as a text branch is by its first message
    branchFrom: () => (branch && !sid && !conv.liveSessionId ? branch.responseId : ''),
    model: callModel,
    // the voice chosen for the call, or none: the setup's own for its model, else the model's default (server side)
    voice: () => callVoice,
    ready: brainReady,
    onPlaced: (s, m, v) => {
      // a new task's first call made the task: from here this conversation is its, and the page lists and keeps it
      if (!sid && !conv.liveSessionId) { conv.adopt(s); setSid(s); onBorn(s); } else onRan();
      const on = m || callModel();
      setLiveModel(on);
      if (on) onCallModel?.(on, v || '');
      feed.current?.end();
      feed.current = callFeed(s);
    },
    onTurn: (ev) => feed.current?.fold(ev),
    onOver: (s) => {
      feed.current?.end();
      feed.current = null;
      onRan();
      if (!s) return;
      onCallOver?.(s);
      void readCallRecord(s, undefined, () => here.current).then((turns) => {
        if (!turns || !here.current) return;
        lastVoice.current = voiceOfTurns(turns);
        setTurnIds(turns.map((x) => String(x.id || ''))); setTurnMem(memoryOfTurns(turns)); setTurnBranch(branchableTurns(turns));
        setTurnModels(turns.map(turnModelOf));
      });
    },
  });
  const calling = voice && inCall(call.s);
  // While a test runs, the harness's live feed is open too: the test's own stream renders its turn,
  // and if that stream drops (a network blink, a restart) the feed carries the rest of it live
  // instead of the turn standing still until the record settles it.
  // (a recorded run reaches no server: nothing to hear)
  useHarnessBus(conv.busy && !recorded ? r.h.id : '');
  // The Agent stack beside the test follows its turn: the layers the current event works through,
  // told to the page only when they change (the stream's deltas leave them as they are).
  const lastAsst = [...conv.msgs].reverse().find((m): m is AsstMsg => m.role === 'assistant');
  // a call's answer being said works through the stack as a text turn does
  const answering = calling && lastAsst?.status === 'running';
  // (a recorded run drawn whole at once is not running: it is drawn as it ended)
  const working = (conv.busy || answering) && !(recorded && whole) ? workingNow(lastAsst, conv.stopping) : null;
  const workSig = working ? working.join(' ') : '';
  const liveRef = useRef(onLive);
  liveRef.current = onLive;
  useEffect(() => { liveRef.current?.(workSig ? workSig.split(' ') : null); }, [workSig]);
  useEffect(() => () => liveRef.current?.(null), []);
  // a turn sent here has ended: its response ID is in the record now
  const wasBusy = useRef(false);
  const branchingRef = useRef(false);
  useEffect(() => {
    const was = wasBusy.current;
    wasBusy.current = conv.busy;
    const live = sid || conv.liveSessionId;
    if (!was || conv.busy || !live) return undefined;
    let alive = true, t: ReturnType<typeof setTimeout> | undefined;
    // a read that fails keeps the IDs already read, and is read again shortly (at most three more times).
    // A turn stopped here can still be saving its files when the stop is answered, and can be branched
    // only once they are kept: while its reply can't be, it is read again, twice at most.
    const read = (n: number, again: number) => loadSessionTurns(live).then(({ turns }) => {
      if (!alive) return;
      setTurnIds(turns.map((x) => String(x.id || ''))); setTurnMem(memoryOfTurns(turns)); setTurnRanOn(ranOnOfTurns(turns));
      const can = branchableTurns(turns);
      setTurnBranch(can);
      const last = turns[turns.length - 1];
      if (branchingRef.current && last && !last.imported && !can[can.length - 1] && again < 2) {
        t = setTimeout(() => void read(0, again + 1), 1500 * 3 ** again);
      }
    }).catch(() => { if (alive && n < 3) t = setTimeout(() => void read(n + 1, again), 1000 * 2 ** n); });
    void read(0, 0);
    return () => { alive = false; if (t) clearTimeout(t); };
  }, [conv.busy, sid, conv.liveSessionId]);
  // What a finished turn remembered is written on its record once the memory has kept it, after the turn ends. The
  // memory says when it writes (its event stream): the turns are read again then, so the line comes as it is true.
  const memRead = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(memRead.current), []);
  useMemoryEvents(conv.msgs.length && !replayed ? memoryId : '', (e) => {
    const live = sid || conv.liveSessionId;
    if (!live || !/^record|^records/.test(e.type)) return;
    clearTimeout(memRead.current);
    memRead.current = setTimeout(() => {
      loadSessionTurns(live).then(({ turns }) => setTurnMem(memoryOfTurns(turns))).catch(() => { /* read again on its next write */ });
    }, 800);
  });
  const started = conv.msgs.length > 0 || !!resume || !!top || !!branch;
  // a branch not sent yet shows the conversation it goes on from, before anything is drawn empty
  useLayoutEffect(() => { if (branch) conv.setMsgs(branch.msgs); },
  // once, as it opens: from here the conversation is the store's
  // eslint-disable-next-line react-hooks/exhaustive-deps
  []);
  // Branch is offered only where the server says it branches (an optional capability), and then only on a
  // reply its turn says can be branched (turnBranch)
  const [branching, setBranching] = useState(false);
  branchingRef.current = branching;
  useEffect(() => {
    let alive = true;
    void sessionBranching().then((ok) => { if (alive) setBranching(ok); });
    return () => { alive = false; };
  }, []);
  // The task this one was branched from, for the line where its history ends. A draft knows it; an
  // opened task is asked only when it holds imported turns, so an ordinary task costs no extra read.
  // A read that fails is read again, a little later, at most three more times: the line is a
  // courtesy, and the task is whole without it.
  const [origin, setOrigin] = useState<{ sid: string; title: string } | null>(() => (branch ? { sid: branch.from, title: branch.title } : null));
  const hasImported = conv.msgs.some((m) => m.imported);
  useEffect(() => {
    if (!resume || !hasImported) return undefined;
    let alive = true, t: ReturnType<typeof setTimeout> | undefined;
    const read = (n: number): Promise<void> => loadSessionOrigin(resume).then(async ({ branchedFrom }) => {
      if (!alive || !branchedFrom) return;
      const src = await loadSessionOrigin(branchedFrom);
      if (alive) setOrigin({ sid: src.missing ? '' : branchedFrom, title: src.title });
    }).catch(() => { if (alive && n < 3) t = setTimeout(() => void read(n + 1), 1000 * 2 ** n); });
    void read(0);
    return () => { alive = false; if (t) clearTimeout(t); };
  }, [resume, hasImported]);
  // a recorded run plays as a live one runs: the page's row and head say it is running until it ends
  const playing = recorded && conv.busy && !whole;
  const replayRef = useRef(onReplay);
  replayRef.current = onReplay;
  useEffect(() => { replayRef.current?.(playing); }, [playing]);
  useEffect(() => () => replayRef.current?.(false), []);
  // a task opened from the list shows its latest turn, as a chat does: the conversation's own
  // scroller goes to its end once the record has drawn
  const chatRef = useRef<HTMLDivElement | null>(null);
  const atEnd = useRef(false);
  useEffect(() => {
    if ((!resume && !branch) || atEnd.current || conv.msgs.length === 0) return;
    atEnd.current = true;
    requestAnimationFrame(() => { const sc = chatRef.current?.querySelector<HTMLElement>('.uac-scroll'); if (sc) sc.scrollTop = sc.scrollHeight; });
  }, [resume, branch, conv.msgs.length]);
  // a question's card shortens the conversation: its end stays in sight (keepEnd.ts). Looked for after every draw, as the
  // scroller comes and goes with what is drawn
  const kept = useRef<{ sc: HTMLElement; off: () => void } | null>(null);
  useEffect(() => {
    const sc = chatRef.current?.querySelector<HTMLElement>('.uac-scroll') || null;
    if (sc === (kept.current?.sc || null)) return;
    kept.current?.off();
    kept.current = sc ? { sc, off: keepEnd(sc) } : null;
  });
  useEffect(() => () => { kept.current?.off(); kept.current = null; }, []);
  // a call's turns not read from the record yet are on the model the call runs on
  const answers = conv.msgs.filter((m) => m.role === 'assistant').length;
  const liveTurnModel = voice && liveModel && answers > turnModels.length ? liveModel : '';
  const mixed = new Set([...turnModels, liveTurnModel].filter(Boolean)).size > 1;
  // the model of the task's latest turn or call, for the page's bar and Agent stack: the call on now once placing it
  // has answered (before it has said anything), else the newest turn's, from the same list the replies' lines read
  const placed = calling && call.s.phase !== 'mic' && call.s.phase !== 'placing';
  const taskModel = (placed && liveModel) || [...turnModels, liveTurnModel].reverse().find(Boolean) || '';
  const modelRef = useRef(onModel);
  modelRef.current = onModel;
  useEffect(() => { modelRef.current?.(taskModel); }, [taskModel]);
  useEffect(() => () => modelRef.current?.(''), []);
  // a past task is opening until its record has been read. One that was read and holds no message (a call
  // that ended before anyone spoke) is open and empty: drawn so, and not as a skeleton that never ends.
  const opening = !!resume && conv.msgs.length === 0 && !conv.loaded;
  /** a message goes out on the model chosen now; the turn is recorded with it once it is taken */
  const sendNow = (text: string, files: { name: string; dataUri: string }[]) => {
    const m = model;
    // a branch's first message is the request that makes it, and stays that until one is taken (a
    // refusal keeps the draft); from then on this is a task like any other
    const branching = branch && !sid && !conv.liveSessionId ? branch.responseId : '';
    void (branching ? conv.send(text, files, { branchFrom: branching }) : conv.send(text, files)).then((took) => {
      if (!took) return;
      setTurnModels((xs) => [...xs, m]);
    });
  };
  // a task whose record could not be read takes no message: it would go on from an unknown point
  const canSend = !conv.busy && !hold && !conv.loadFailed && (input.trim() || att) && modelAvailability(target.backend, model) !== 'no';
  // A setup's recorded first run, played back here: it reaches no server and takes nothing. In order
  // and in proportion, at most REPLAY_MAX_MS long; opened from the list, whole at once.
  const autoSent = useRef(false);
  const play = (all: boolean) => {
    if (!recording) return;
    autoSent.current = true;
    setReplayed(true); setWhole(all); setInput('');
    const speed = all ? 0 : 1 / replaySpeed(recording);
    conv.replay(recording.request, recording.events.map((e) => ({ t: e.t * speed, ev: e.ev })), (f) => recordedFile(recording, f), recording.durMs * speed);
  };
  // The recorded task opened from the list is drawn whole at once. A first test the caller says runs
  // now is sent once, as soon as it can be (New setup hands none over that way: its first request
  // waits in the box, Richard 2026-10-19 "Ready in the box").
  useEffect(() => {
    // (a voice setup's task takes no typed message: nothing is ever sent for it)
    if (autoSent.current || hold || voice) return;
    if (recording && instant) { play(true); return; }
    if (recording || !first?.send || !canSend || !input.trim()) return;
    autoSent.current = true;
    sendNow(input.trim(), []);
  // the first test, once, as soon as it can be sent
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canSend, input, conv, hold, recording, instant, first?.send]);
  // An unchanged demo's first request waits in the box like any example, and sending it as it was
  // recorded plays its recorded run instead of a live one (compressed, spending nothing). Changed, or
  // with a file attached, it is a request of the person's own and runs live.
  const replayNow = !!recording && !instant && !replayed && !att && !!input.trim() && input.trim() === recording.request.trim();
  const canGo = replayNow ? !conv.busy && !hold : canSend;
  // the recorded run, finished and offered as a conversation like any other (start/fork.ts): the first
  // message written under it starts a task of yours carrying the recording as its earlier messages
  const forkable = recorded && !!recording && offerFork;
  const fork = async () => {
    const text = input.trim();
    if (!text || !recording || forking.current) return;
    forking.current = true;
    const answer = conv.msgs.filter((x): x is AsstMsg => x.role === 'assistant')
      .map((a) => a.blocks.filter((b) => b.kind === 'text' && !b.error).map((b) => (b.kind === 'text' ? b.text : '')).join('\n\n')).join('\n\n');
    // the run's own files go with its request (the imported turn); a file the person attached goes
    // with their message, as always
    const own = att ? [{ name: att.name, dataUri: att.dataUri }] : [];
    // the run's files that cannot be read (after their own retries) stop the fork: nothing is sent
    // without them, and the message stays in the box
    let runFiles: Awaited<ReturnType<typeof forkFiles>>;
    try { runFiles = await forkFiles(recording); }
    catch { forking.current = false; toast('The recorded files could not be read just now. Try again.'); return; }
    const m = model;
    setForked(true);
    // from here the recorded run is this task's imported first turn: quoted, never the agent's own
    conv.setMsgs((ms) => ms.map((x) => ({ ...x, imported: true as const })));
    const took = await conv.send(text, own, { input: forkInput(recording, answer, text, runFiles, own) });
    forking.current = false;
    if (!took) { setForked(false); conv.setMsgs((ms) => ms.map(({ imported: _i, ...x }) => x)); return; }
    setTurnModels([recording.model, m]);
  };
  // a fork's first turn, read back once it has ended: kept whole (the recording imported as its first
  // turn), or not, which keeps the recorded task read only in this browser from then on
  const forkRead = useRef(false);
  useEffect(() => {
    const live = sid || conv.liveSessionId;
    if (!forked || conv.busy || !live || forkRead.current) return;
    forkRead.current = true;
    loadSessionTurns(live).then(({ turns }) => noteFork(importedFirst(turns))).catch(() => { /* asked again on the next fork */ });
  }, [forked, conv.busy, sid, conv.liveSessionId]);
  const send = () => {
    if (replayNow) { if (canGo) play(false); return; }
    if (!canSend) return;
    if (forkable) { void fork(); return; }
    // a file alone goes as it is: no words are put in the person's mouth
    sendNow(input.trim(), att ? [{ name: att.name, dataUri: att.dataUri }] : []);
  };
  const pick = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > MAX_FILE) { toast('That file is over 25 MB. Choose a smaller one.'); return; }
    try { setAtt(await readFile(f)); } catch { toast('That file could not be read. Try another.'); }
  };
  // a request your own app can send to carry on this conversation from a reply: the reply's ID as
  // previous_response_id and a placeholder for the next message; the reply's model when it is not the
  // setup's own, the setup's ID, the test's headers with placeholders for their values, and the app's
  // own key, named and never filled in
  const copyNext = async (turnIndex: number, rid: string) => {
    const body: Record<string, unknown> = { input: NEXT_MSG, previous_response_id: rid };
    const tm = turnModels[turnIndex] || model;
    if (tm && tm !== defaultModel) body.model = tm;
    body.metadata = { harness_id: r.h.id };
    const hdrs = Object.keys(headerValues).filter((k) => headerValues[k]).map((k) => `  -H "${k}: <value>" \\\n`).join('');
    const text = `curl ${API_BASE}/v1/responses \\\n  -H "Authorization: Bearer $HR_API_KEY" \\\n  -H "Content-Type: application/json" \\\n${hdrs}  -d '${JSON.stringify(body, null, 2).replace(/'/g, "'\\''")}'`;
    try { await navigator.clipboard.writeText(text); toast('Copied'); } catch { toast('Text selected. Press Cmd or Ctrl + C.'); }
  };

  // the composer (leanComposer): the box, attach, the model in its bar, send. A recorded run where this
  // server cannot continue one has a bar in its place: what it is, and Follow up (a task of yours)
  // The question the last turn ended on, while it is the person's to answer (Tasks 3.2). Writing in
  // the composer instead passes it over, which the server records.
  const last = conv.msgs[conv.msgs.length - 1];
  const asking = !recorded && !conv.busy && last?.role === 'assistant' && last.status === 'incomplete' ? last.inputRequest : undefined;
  // what was entered on it, given back when the answer does not go through (conv.answerFailed)
  const entered = useRef<{ id: string; was: Entered } | null>(null);
  const answerCard = asking ? (
    <InputRequestCard key={asking.id} request={asking} disabled={conv.busy || hold}
      entered={entered.current?.id === asking.id ? entered.current.was : undefined}
      refused={conv.answerFailed?.id === asking.id ? conv.answerFailed : null}
      onAnswer={(reply, shown, was) => { entered.current = { id: asking.id, was }; void conv.send(shown, [], { input: [{ type: 'input_response', input_request_id: asking.id, ...reply }] }); }} />
  ) : null;
  // while a question waits, the box under it says it takes a reply of the person's own (which passes the question over);
  // one that has closed or expired is not waiting, and its note already says to write a message
  const waiting = asking && !asking.closed && !requestExpired(asking) ? asking : undefined;
  const replyPh = waiting ? 'Or reply directly…' : '';
  // a voice setup's task has the call in the composer's place, and no message box. A setup in another workspace than
  // the console's runs only there: its place says where, with a way to go (the page's link was opened from there)
  const needsKey = voice ? needsKeyLine(oob?.backend, callModel() || defaultModel || oobDefaultModel(oob)) : null;
  const composer = (ph: string) => (away ? (
    <div className="readonly" data-testid="ws-away"><span>{awayWords(away.name, voice)}</span>
      {away.switchTo ? <button type="button" className="btn small" aria-label={`Switch to ${away.name}`} onClick={away.switchTo}>Switch</button> : null}
    </div>
  ) : voice && callShowing(call.s) ? (
    <CallBar v={call} off={callsOn === false} picker={pgOpts()} hint={`Call ${r.h.name}`}
      model={callModel() || defaultModel || oobDefaultModel(oob)} voice={voiceShown}
      brainFix={<Link className="link-q inl" href={brainHref(r.h.id)} data-testid="call-brain-fix">Open Settings</Link>} />
  ) : voice && !(recorded && !offerFork) ? (
    // between calls a voice setup's task takes typed words too, as a typed turn the Realtime base answers in text,
    // with Start call beside send (Richard 12-02: "the input box should also support text input")
    <>{callsOn === false ? <div className="uac-notice" role="status" data-testid="call-off">Calls are turned off on this instance.</div>
      : noMicHere() ? <div className="uac-notice" role="status" data-testid="call-nomic">{noMicHere()}</div>
      : needsKey ? <div className="uac-notice" role="status" data-testid="call-nokey">{needsKey}</div>
      : callNotice(call.s) ? <div className="uac-notice" role="status" data-testid="call-why">{callNotice(call.s)}</div> : null}
      {answerCard}<AgentComposer value={input} onChange={setInput} onSend={send} onStop={playing ? undefined : () => conv.stop()}
      running={conv.busy} stopping={conv.stopping} sendDisabled={!canGo}
      placeholder={replyPh || (callsOn === false || noMicHere() || needsKey ? ph : `Type a message, or call ${r.h.name}`)} runningPlaceholder="Working on it. Write your next message here."
      ariaLabel={`Message ${r.h.name}`} inputId="input" inputRef={ta} left={pgOpts()}
      right={callsOn === false || noMicHere() || needsKey ? undefined : <StartCallButton v={call} disabled={conv.busy} />}
      labels={{ send: 'Send' }} /></>
  ) : recorded && !offerFork ? (
    <div className="readonly"><span>Recorded task</span>
      {onFollowUp ? <button type="button" className="btn small" onClick={onFollowUp}>Follow up</button> : null}
    </div>
  ) : (
    <>{answerCard}<AgentComposer value={input} onChange={setInput} onSend={send} onStop={playing ? undefined : () => conv.stop()}
      running={conv.busy} stopping={conv.stopping} sendDisabled={!canGo}
      placeholder={replyPh || ph} runningPlaceholder="Working on it. Write your next message here."
      ariaLabel={ph.replace(/…$/, '')} inputId="input" inputRef={ta}
      attachments={att ? [{ name: att.name, src: att.dataUri }] : []} onRemoveAttachment={() => setAtt(null)}
      onAttachFiles={(fl) => void pick(fl[0])} accept={ACCEPT} left={pgOpts()}
      labels={{ send: 'Run task' }} /></>
  ));
  const { mark, motion } = harnessMark(r.h.base);
  const asked = conv.msgs.filter((m) => m.role === 'user').length;
  // its first message, when it is the example New setup wrote (a request as your app would send it),
  // says so (the design's m.req)
  const firstMsg = conv.msgs.find((m) => m.role === 'user');
  const example = replayed || (!!first?.setup && !!first.input.trim() && firstMsg?.role === 'user' && firstMsg.text.trim() === first.input.trim());
  // the setup's first test, once it has run: the design's Next bar (bsNext) ends its thread. The hosted
  // console also takes it away once a task has come from an app; this edition's task cards do not say
  // where a task came from (a task sent with an API key carries the member who made the key, as one sent
  // here does), so it ends the first test only, which is where the hosted console shows it before an
  // app has connected
  const next = (!!first?.setup || !!setupFirst) && !conv.busy && !calling && !waiting && conv.msgs.some((m) => m.role === 'assistant' && m.status !== 'running');
  // what this task made, for the links a reply makes to its own files (TaskThread Md)
  const produced = useMemo(() => conv.msgs.flatMap((m) => (m.role === 'assistant' ? m.files.map((f) => f.filename) : [])), [conv.msgs]);
  // (a branch not sent yet has no files of its own: its links read the task it goes on from)
  const liveSid = sid || conv.liveSessionId || branch?.from || undefined;
  // a click on a reply's link to one of them opens it beside the conversation, read with the sign-in, as
  // its card does; the link's own address is the public one, which opens only a shared task's files (#594)
  const openLinked = (path: string) => {
    const to = linkedFile(filesOf(conv.msgs), path, liveSid);
    if (to) onPreview(to.files, to.key);
  };
  const md = (text: string) => <Md text={text} sid={liveSid} harnessId={r.h.id} produced={produced} onOpen={openLinked} />;
  const copyRid = async (id: string) => { try { await navigator.clipboard.writeText(id); toast('Copied'); } catch { toast('Text selected. Press Cmd or Ctrl + C.'); } };
  const copyReply = async (text: string) => {
    try { await navigator.clipboard.writeText(text); toast('Copied'); } catch { toast('Couldn’t copy automatically. Try again.'); }
  };
  /** a reply's one quiet line, after it (agentMeta, am-foot): the model when it is not the setup's own
   *  (every reply's, once the test has run on more than one), how it ended, and its actions */
  const foot = (t: number, m: AsstMsg) => {
    const tm = turnModels[t] || (t >= turnModels.length ? liveTurnModel || (voice ? '' : model) : '');
    const note = tm && (tm !== defaultModel || mixed) ? tm : '';
    // how long it took: the turn's own clock when this page watched it, else what the record kept. A
    // turn that did not finish says so in its own outcome line above (stopped, incomplete, failed)
    const c = m.clock;
    const ms = c && c.startedAt != null && c.endedAt != null ? c.endedAt - c.startedAt : m.elapsed != null ? m.elapsed * 1000 : null;
    // a recorded run says the time it took when it ran, however fast it is played
    const rec0 = replayed && t === 0 && !!recording;
    const took = rec0 && recording ? recording.durMs : ms;
    // a turn read back from its record with no figure of its own: from when the record says it began to when it ended,
    // in the whole seconds the record keeps (conversation.ts turnSpan)
    const end = m.status === 'done' ? doneLabel(took, m.span) : '';
    const rid = turnIds[t] || '';
    const bits: React.ReactNode[] = [];
    if (rec0) bits.push(<span key="rec" className="replay-tag">Recorded</span>);
    if (note) bits.push(<span key="m">{r.baseName} · <span className="mono">{note}</span></span>);
    // the key it ran through, when that is not the one the model list names for it
    const listed = tm ? modelRunsOn(oob?.backend, tm) : '';
    if (listed && turnRanOn[t] && turnRanOn[t] !== listed) bits.push(<span key="k">Ran on your {providerName(turnRanOn[t])} key</span>);
    if (end) bits.push(<span key="e">{end}</span>);
    // what this turn recalled: what its memory searches found, read from the searches themselves (memorySteps.ts), and
    // what the platform recalled for it as it began, which its record counts (there is no step for that)
    const done = m.status !== 'running';
    const found = done ? recalledIn(m) : null, atStart = done ? turnMem[t]?.atStart || 0 : 0;
    const recalled = recalledLine(found, atStart);
    if (recalled) bits.push(<span key="rcl" className="pg-mem pg-recalled" title={recalledTitle(found, atStart)}>{recalled}</span>);
    // what this turn remembered, linked to where it was kept: a record in a person's memory opens on the agent's
    // memory's page, the person's record open in it, so Back is the agent's memory
    const kept = done ? turnMem[t]?.kept || null : null;
    if (kept?.failed) {
      const said = failedLine(kept.reason || '');
      bits.push(<span key="mem" className="pg-mem pg-mem-failed" title={said}>{said}</span>);
    } else if (kept) {
      const said = `Remembered ${kept.count} ${kept.count === 1 ? 'thing' : 'things'}`;
      const mid = kept.memoryId || memoryId;
      const rec = kept.records[0];
      bits.push(mid ? (
        <Link key="mem" className="pg-mem" href={recordHref(memoryId, rec?.memory_id || mid, rec?.id)} title="Open what it remembered">{said}</Link>
      ) : <span key="mem" className="pg-mem">{said}</span>);
    }
    // its actions, after the words, once it has finished: the reply itself as Markdown (the one most
    // people want, first), its ID, and a request that carries on from it (not on a recorded run,
    // which no server holds)
    const acts: React.ReactNode[] = [];
    const asMd = m.status !== 'running' ? replyMarkdown(m.blocks, m.files.filter((f) => !isInternalOutput(f.filename))) : '';
    if (asMd) {
      acts.push(<button key="md" type="button" className="icon-btn xs" aria-label="Copy reply"
        title="Copy this reply as Markdown" onClick={() => void copyReply(asMd)}>{COPY}</button>);
    }
    if (rid) {
      acts.push(<button key="r" type="button" className="icon-btn xs" aria-label="Copy response ID"
        title="Copy response ID" onClick={() => void copyRid(rid)}>{HASH}</button>);
      if (!rec0 && !voice && m.status !== 'running') {
        acts.push(<button key="c" type="button" className="icon-btn xs" aria-label="Copy a request that continues this conversation"
          title="Copy a request that continues from here" onClick={() => void copyNext(t, rid)}>{CODE}</button>);
      }
      // only where the turn says a branch from it will be made: the server refuses one from a reply it
      // holds no branch point for (one from before branching, one whose files weren't kept, a turn the
      // task brought with it). A reply deleted since this was read is still refused (conversation.ts
      // branchRefusal says so in words).
      const source = sid || conv.liveSessionId;
      if (branching && !calling && turnBranch[t] === true && onBranch && source && !recorded && !m.imported && m.status !== 'running') {
        acts.push(<button key="b" type="button" className="icon-btn xs" aria-label="Branch in a new task"
          title="Branch from here in a new task" onClick={() => {
            const firstAsked = conv.msgs.find((x) => x.role === 'user');
            onBranch({ from: source, title: taskTitle || (firstAsked?.role === 'user' ? firstAsked.text.split('\n')[0] : ''), responseId: rid,
              msgs: branchMsgs(conv.msgs, m), models: turnModels.slice(0, t + 1), model: turnModels[t] || '' });
          }}>{BRANCH_ICON}</button>);
      }
    }
    return (
      <span className="agent-meta pg-turn-meta">
        {bits.flatMap((b, i) => (i ? [<span key={`s${i}`} aria-hidden="true">·</span>, b] : [b]))}
        {acts.length ? <span className="pg-acts">{acts}</span> : null}
      </span>
    );
  };

  return (
    <div ref={chatRef} className={`agent-chat${started ? ' pg-on' : ''}`}>
      {!started ? (
        <div className="tk-newp">
          <div className="ac-hero">{composer(`Send ${r.h.name} a task to test…`)}</div>
        </div>
      ) : opening && conv.loadFailed ? (
        // the task's record could not be read: said, with Try again; nothing is drawn as if it were empty
        <div className="thread-inner pg-opening">
          <div className="empty-list ld-fail" role="alert">This task could not be read just now.{' '}
            <button type="button" className="link-q inl" onClick={conv.reload}>Try again</button></div>
        </div>
      ) : opening ? (
        <Skel label="Opening the task" className="thread-inner pg-opening"><SkThread /></Skel>
      ) : (
        <AgentConversation mode="pane" running={conv.busy || answering} mark={mark} motion={motion} followKey={asked}
          composer={composer(conv.msgs.length ? 'Follow up…' : `Send ${r.h.name} a task to test…`)}>
          <div className="thread-inner" id="threadInner">
            {top}
            <AgentTurns msgs={conv.msgs} onCard={waiting?.id} base={r.h.base} md={md}
              userLabel={example ? (t: number) => (t === 0 ? <span className="from">Example task from your app</span> : null) : undefined}
              files={(m) => (m.status === 'running' ? null : <FileCards files={m.files || []} active={previewKey} onOpen={(k) => onPreview(filesOf(conv.msgs), k)} zipName={taskTitle || r.h.name} />)}
              actions={foot}
              after={origin ? (t: number) => (t === importedTurnCount(conv.msgs) - 1
                ? <BranchMark href={origin.sid && taskHref ? taskHref(origin.sid) : ''} title={origin.title} /> : null) : undefined} />
            {next ? <NextBar id={r.h.id} name={r.h.name} tower={r.tower} about={r.h.systemPrompt || ''} /> : null}
          </div>
        </AgentConversation>
      )}
    </div>
  );
}

/** Codex runs a -codex model only in a task no other model family has used (the service refuses the
 *  switch in words, measured 2026-09-05: such a model runs without its tools there). */
const codexFamily = (m: string) => (/-codex$/i.test(m.trim()) ? 'codex' : 'gpt');
const codexOnly = (m: string) => `Codex runs ${m} only in a task no other model has used. Start a new task for it.`;
function codexBlocked(backend: string | null | undefined, seen: string[], m: string): boolean {
  if (backend !== 'codex' || codexFamily(m) !== 'codex') return false;
  return seen.some((x) => x && codexFamily(x) !== 'codex');
}

export interface Slot {
  /** a new key mounts a fresh test */
  key: string;
  /** a past test to continue (its session), or null for a new one */
  resume: string | null;
  /** what a new task's box starts with (New setup's first test) */
  first?: FirstTest | null;
  /** the setup's recorded first task (start/replay.ts), opened from the list: shown whole, read only */
  recorded?: RecordedRun | null;
  /** a branch of a task, not sent yet (branch.ts) */
  branch?: BranchDraft | null;
}

/** the longest a call waits for its brain model to be saved */
const BRAIN_WAIT_MS = 5000;

export function Playground({ r, onRan, onCallOver, slot, onBorn, onPreview, previewKey = null, onLive, taskTitle, onFollowUp, onReplay, handedRec = null, onBranch, taskHref, onModel, away = null }: {
  r: SetupRow; onRan: () => void;
  /** a call here is over: its task is still written as running for a moment */
  onCallOver?: (sid: string) => void;
  /** the setup is in another workspace than the console's: its tasks are read here, and run only there */
  away?: Away | null;
  /** the open task's model, its latest turn's or call's ('' before it has run one): the page's bar and Agent stack */
  onModel?: (model: string) => void;
  /** the setup's first request handed over by its save, for an unchanged demo: the recorded run its
   *  send plays (the page's: its build's, or the setup's own when the page opened cold) */
  handedRec?: RecordedRun | null;
  /** a recorded first task's Follow up: a new task, run live */
  onFollowUp?: () => void;
  /** a reply's Branch action: open the new conversation */
  onBranch?: (b: BranchDraft) => void;
  /** the address of one of this setup's tasks */
  taskHref?: (sid: string) => string;
  /** the recorded first task is playing (true) or has ended (false) */
  onReplay?: (playing: boolean) => void;
  /** the open task's title, as its bar shows it */
  taskTitle?: string;
  /** the task shown: a past one to continue, or a new one */
  slot: Slot;
  /** a new test got its task (the page keeps it in the address and marks it in the list) */
  onBorn: (sid: string) => void;
  /** a produced file was opened: the page shows it beside the conversation */
  onPreview: (files: OpenFile[], key: string) => void;
  previewKey?: string | null;
  /** the bricks the open test's turn is working through now, or null: the page's Agent stack lights them */
  onLive?: (working: string[] | null) => void;
}) {
  // A new setup's first task (start/build.ts): New setup handed it over, and while the save goes on
  // it waits under the save card; once the save has ended its request waits in the box until the
  // person sends it (a demo's sent as recorded plays its recorded run).
  const b = useBuildOf(r.h.id);
  // the agent's own memory, where its turns' remembered records are (0.40; none before)
  const own = useAgentMemory(r.h.id);
  const handed = !slot.resume && !!slot.first?.setup;
  const live = handed && b ? b : null;
  const hold = !!live && live.phase !== 'done';
  const first: FirstTest | null = slot.resume ? null : live && slot.first
    ? { ...slot.first, input: live.first?.input ?? slot.first.input, send: live.phase === 'done' && !!live.first?.send, free: false }
    : slot.first || null;
  // the card's skills and tools are the setup's own once it is saved, as the Agent stack counts them;
  // a recorded first task starts with it too, and so does the first test's task once it has one
  const card = live?.asm ? <Assembly s={withRecord(live.asm, r)} />
    : slot.recorded ? (b?.asm ? <Assembly s={withRecord(b.asm, r)} /> : <RecordCard r={r} />)
      : slot.resume && b?.asm && b.firstSid === slot.resume ? <Assembly s={withRecord(b.asm, r)} /> : null;
  // the rest of its save did not answer (start/build.ts): said under the card, with Try again; the
  // first request stays held until the save has ended
  const top = live?.phase === 'failed' ? (
    <>{card}<div className="bd-fail" role="alert"><span>{live.error}</span>
      <button type="button" className="btn small primary" onClick={() => retryBuild(live.key)}>Try again</button></div></>
  ) : card;
  const catalog = useModelCatalogRead();   // the server's model list: the picker offers nothing else
  const cat = catalog.value;
  const oob = oobById(r.h.base);
  // a Realtime setup's task is called, not written to: the same picker chooses each call's model
  const voice = isVoiceBase(r.h.base);
  // the setup's own model; '' when it has none: a message sent with no model runs on the setup's
  // default, or, in a task that has run, on its last model (the server decides; nothing is guessed here)
  const defaultModel = r.h.defaultModel || '';
  const harnessDefault = oobDefaultModel(oob);
  // the setup's own model (or its default), then every model its base runs that a provider serves now;
  // null until the catalog has landed (before it, every model reads as unknown)
  const models = useMemo<string[] | null>(() => {
    if (!cat) return null;
    const runs = oobModels(oob).filter((m) => modelAvailability(oob?.backend, m) === 'yes');
    const own = r.h.defaultModel ? (modelAvailability(oob?.backend, r.h.defaultModel) !== 'no' ? [r.h.defaultModel] : []) : [''];
    return [...own, ...runs.filter((m) => !own.includes(m))];
  }, [cat, oob, r.h.defaultModel]);
  // a past task goes on with no model named (its last one, server side) until its record says which
  const [model, setModel] = useState(slot.resume ? '' : slot.branch?.model || defaultModel);
  // a call's voice, chosen for it: '' until one is (the setup's own for the call's model, else the model's default,
  // as the service chooses), and a past call's task opens on its last call's voice (onSeen)
  const [callVoice, setCallVoice] = useState('');
  // a new task starts on the setup's own model; a past one on the model it last ran (onSeen)
  const slotKey = useRef(slot.key);
  useEffect(() => {
    if (slotKey.current === slot.key) return;
    slotKey.current = slot.key;
    // (a branch starts on the model of the reply it goes on from)
    setModel(slot.resume ? '' : slot.branch?.model || defaultModel);
    setCallVoice('');
  }, [slot.key, slot.resume, slot.branch, defaultModel]);
  const [seen, setSeen] = useState<string[]>([]);
  const [started, setStarted] = useState(false);
  const [pop, setPop] = useState<'model' | 'headers' | null>(null);
  const [q, setQ] = useState('');
  const [hv, setHv] = useState<Record<string, string>>({});
  // (a call sends no headers: a voice setup's bar offers none)
  const declared = voice ? [] : (r.h.additionalHeaders || []).filter(Boolean);
  const nset = declared.filter((h) => (hv[h] || '').trim()).length;
  const optsRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const pkRef = useRef<HTMLButtonElement | null>(null);
  const hdRef = useRef<HTMLButtonElement | null>(null);
  const [pos, setPos] = useState<CSSProperties | null>(null);
  useEffect(() => {
    if (!pop) return;
    const down = (e: MouseEvent) => { const t = e.target as Node; if (!optsRef.current?.contains(t) && !popRef.current?.contains(t)) setPop(null); };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { const b = pop === 'headers' ? hdRef.current : pkRef.current; setPop(null); b?.focus(); } };
    document.addEventListener('mousedown', down); document.addEventListener('keydown', key);
    return () => { document.removeEventListener('mousedown', down); document.removeEventListener('keydown', key); };
  }, [pop]);
  // the list is fixed to the window (it must not be cut by the conversation's scroll): it sits under
  // its pill, or over it when the window has no room below (the composer at the foot of a task)
  const place = useCallback(() => {
    const b = pop === 'headers' ? hdRef.current : pkRef.current;
    if (!b || !pop) { setPos(null); return; }
    const rc = b.getBoundingClientRect(), vw = window.innerWidth, vh = window.innerHeight;
    const w = Math.min(pop === 'headers' ? 400 : 360, vw - 24), left = Math.min(Math.max(12, rc.left), vw - w - 12);
    const below = vh - rc.bottom - 16, above = rc.top - 16, up = below < 260 && above > below;
    const mh = Math.max(180, Math.min(pop === 'headers' ? 440 : 380, up ? above : below));
    setPos(up ? { left, width: w, maxHeight: mh, top: 'auto', bottom: vh - rc.top + 6 } : { left, width: w, maxHeight: mh, bottom: 'auto', top: rc.bottom + 6 });
  }, [pop]);
  useLayoutEffect(() => { place(); }, [place]);
  useEffect(() => {
    if (!pop) return;
    window.addEventListener('resize', place); window.addEventListener('scroll', place, true);
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true); };
  }, [pop, place]);
  // a past test opens on the model it last ran, and a past call's task on the voice its last call spoke in
  const onSeen = useCallback((ms: string[], resumed: boolean, lastVoice?: string) => {
    setSeen(ms);
    setStarted(ms.length > 0);
    const last = [...ms].reverse().find(Boolean);
    if (resumed && last) setModel(last);
    if (resumed && lastVoice) setCallVoice(lastVoice);
  }, []);

  // what the pill and the list call a model; '' is the setup's default, or a past task's own last model
  const nameOf = (m: string) => m || (slot.resume ? 'Same model' : `Harness default${harnessDefault ? ` (${harnessDefault})` : ''}`);
  const cantRun = !!model && modelAvailability(oob?.backend, model) === 'no';
  const shown = (models || []).filter((m) => nameOf(m).toLowerCase().includes(q.trim().toLowerCase()));
  // the model a call is placed on for a choice: '' is the task's last model, else the setup's own (Test callModel)
  const callOn = (m: string) => m || [...seen].reverse().find(Boolean) || defaultModel || harnessDefault;
  // the voices of the model the next call runs on, and the one it speaks in (voiceFor: the one chosen, else the
  // setup's own, else the model's default); none before the server's catalog lists them
  const voices = voice ? modelVoices(oob?.backend, callOn(model)) : [];
  const voiceNow = voiceFor(voices, callVoice, r.h.voice);
  const shownVoices = voices.filter((v) => v.label.toLowerCase().includes(q.trim().toLowerCase()));
  // the brain model a GPT-Live voice model thinks with, between the model and the voice. It is the setup's
  // own (a call names none), so one chosen here is saved on the setup; a setup with none is given the one shown when
  // its call is placed
  const [brainPick, setBrainPick] = useState('');
  const brains = voice ? modelBrains(oob?.backend, callOn(model)) : [];
  const brainNow = brains.find((b) => b.id === brainPick) || brains.find((b) => b.id === r.h.brainModel) || brains[0];
  const brainSaved = useRef(r.h.brainModel || '');
  useEffect(() => { brainSaved.current = r.h.brainModel || ''; }, [r.h.id, r.h.brainModel]);
  const brainSaving = useRef<Promise<void>>(Promise.resolve());
  const saveBrain = (id: string) => {
    brainSaving.current = brainSaving.current.then(async () => {
      if (!id || brainSaved.current === id) return;
      try {
        const h = await getCustom(r.h.id);
        if (!h) throw new Error('');
        await saveCustom({ ...h, brainModel: id });
        brainSaved.current = id;
        onRan();
      } catch { setBrainPick(''); toast('The brain model wasn’t saved. Try again.'); }
    });
    return brainSaving.current;
  };
  // before a call: what is shown is saved, and one the setup had that is not offered any more is said. A save that hangs
  // does not hold the call: the service answers for itself where the setup has no brain model
  const brainReady = async () => {
    if (!brainNow) return;
    const had = brainSaved.current;
    if (had && !brains.some((b) => b.id === had)) toast(`${had} isn’t offered any more. This call uses ${brainNow.label}.`);
    let t: ReturnType<typeof setTimeout> | undefined;
    await Promise.race([saveBrain(brainNow.id), new Promise<void>((done) => { t = setTimeout(done, BRAIN_WAIT_MS); })]);
    clearTimeout(t);
  };
  const chooseBrain = (id: string) => { setBrainPick(id); setPop(null); setQ(''); pkRef.current?.focus(); void saveBrain(id); };
  const shownBrains = brains.filter((b) => b.label.toLowerCase().includes(q.trim().toLowerCase()));
  const choose = (m: string) => {
    // the list only names models: why this one cannot go on here is said when it is chosen
    if (codexBlocked(oob?.backend, seen, m)) { toast(codexOnly(m)); return; }
    setModel(m);
    // the voice cascades from the model: kept where the model has it, else back on that model's default
    if (callVoice && !modelVoices(oob?.backend, callOn(m)).some((v) => v.id.toLowerCase() === callVoice.toLowerCase())) setCallVoice('');
    setPop(null); setQ(''); pkRef.current?.focus();
  };
  const chooseVoice = (id: string) => { setCallVoice(id); setPop(null); setQ(''); pkRef.current?.focus(); };
  const forWhat = voice ? `${voices.length ? 'Model and voice' : 'Model'} for ${started ? 'your next call' : 'this call'}`
    : started ? 'Model for your next message' : 'Model for this test';
  // the composer's bar holds the model, as in Claude Code (pgOpts in the bar)
  const pgOpts = () => (
    <div className="pg-opts in-bar" ref={optsRef}>
      <button ref={pkRef} type="button" className={`nw-pk${pop === 'model' ? ' on' : ''}`} aria-haspopup="listbox" aria-expanded={pop === 'model'}
        title={cantRun ? `${model} cannot run right now. Choose another model.` : forWhat}
        aria-label={`${forWhat}: ${nameOf(model)}${brainNow ? `, brain model ${brainNow.label}` : ''}${voiceNow ? `, voice ${voiceNow.label}` : ''}${cantRun ? ', cannot run right now' : ''}`}
        onClick={() => setPop(pop === 'model' ? null : 'model')}><b className={model ? 'mono' : undefined}>{nameOf(model)}</b>
        {brainNow ? <span className="pk-brain" data-testid="pick-brain">{`·\u00a0${brainNow.label}`}</span> : null}
        {voiceNow ? <span data-testid="pick-voice">{`·\u00a0${voiceNow.label}`}</span> : null}{cantRun ? <small className="warn">can’t run now</small> : null}{CHEV}</button>
      {declared.length
        ? <button ref={hdRef} type="button" className={`nw-pk${pop === 'headers' ? ' on' : ''}`} aria-haspopup="dialog" aria-expanded={pop === 'headers'}
            title="Header values for this test" onClick={() => setPop(pop === 'headers' ? null : 'headers')}><span>Headers</span><b>{nset} of {declared.length}</b>{CHEV}</button>
        : null}
    </div>
  );
  const headersPop = pop === 'headers' && pos ? (
    <div ref={popRef} className="nw-pop pg-pop pl-dd pl-fly pg-hdr pg-hdr-fly" role="dialog" aria-label="Header values for this test" style={pos}>
      <p className="nw-popn">For this test only. Not saved.</p>
      {declared.map((h) => (
        <label key={h} className="pg-hf"><span className="mono">{h}</span>
          <input className="set-in" placeholder="Value" value={hv[h] || ''} autoComplete="off" spellCheck={false} onChange={(e) => setHv({ ...hv, [h]: e.target.value })} />
        </label>
      ))}
      <div className="pg-hdr-f"><button type="button" className="btn small" onClick={() => { setPop(null); hdRef.current?.focus(); }}>Done</button></div>
    </div>
  ) : null;
  const modelPop = pop === 'model' && pos ? (
    <div ref={popRef} className="nw-pop pg-pop pl-dd pl-fly pg-mpop" role="listbox" aria-label={forWhat} style={pos}>
      {models === null && catalog.failed ? (
        <div className="dd-empty" role="alert">The models could not be read just now. <button type="button" className="link-q inl" onClick={catalog.retry}>Try again</button></div>
      ) : models === null ? (
        <Skel label="Reading the models"><div className="pg-msk">{[60, 72, 54, 66].map((w, i) => <SkLine key={i} w={`${w}%`} h={12} style={{ margin: '10px 8px' }} />)}</div></Skel>
      ) : (
        <>
          <div className="dd-s"><input className="dd-q" autoFocus placeholder={voices.length ? 'Search models and voices' : `Search ${models.filter(Boolean).length} models`}
            autoComplete="off" spellCheck={false} aria-label={voices.length ? 'Search models and voices' : 'Search models'}
            value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => {
              const f = shown.find((m) => !codexBlocked(oob?.backend, seen, m));
              if (e.key !== 'Enter') return;
              if (f !== undefined) choose(f); else if (shownVoices[0]) chooseVoice(shownVoices[0].id);
            }} /></div>
          {/* a call's model, then the voices of the model it is on (Richard 12-01): one menu, the voice cascading from the model */}
          <div role="group" aria-label="Model">
            {voices.length ? <span className="dd-gh" aria-hidden="true">Model</span> : null}
            {shown.length ? shown.map((m) => {
              const no = codexBlocked(oob?.backend, seen, m);
              return (
                <button key={m} type="button" className={`nw-opt dd-o${m === model ? ' sel' : ''}${no ? ' pg-no' : ''}`} role="option" aria-selected={m === model} aria-disabled={no || undefined}
                  title={no ? codexOnly(m) : undefined} onClick={() => choose(m)}>
                  <span className="chk">{m === model ? CHECK : null}</span>
                  <b className={m ? 'mono' : undefined}>{nameOf(m)}</b>
                </button>
              );
            }) : (voices.length && shownVoices.length) || modelsNeeding(oob?.backend).length ? null
              : <div className="dd-empty">{models.filter(Boolean).length ? 'No model matches.' : `No model of ${r.baseName} can run right now.`}</div>}
            <NeedsKeyRows backend={oob?.backend} q={q} />
          </div>
          {shownBrains.length || (voice && !brains.length && modelTakesBrain(oob?.backend, callOn(model)) && !needsKeyLine(oob?.backend, callOn(model))) ? (
            <div role="group" aria-label={`Brain model of ${callOn(model)}`} data-testid="brain-group">
              <span className="dd-gh" aria-hidden="true">Brain model</span>
              {brains.length ? null : <div className="dd-empty">No brain model is set up on this instance.</div>}
              {shownBrains.map((b) => {
                const on = b.id === brainNow?.id;
                return (
                  <button key={b.id} type="button" className={`nw-opt dd-o${on ? ' sel' : ''}`} role="option" aria-selected={on} onClick={() => chooseBrain(b.id)}>
                    <span className="chk">{on ? CHECK : null}</span><b className={b.label === b.id ? 'mono' : undefined}>{b.label}</b>
                  </button>
                );
              })}
            </div>
          ) : null}
          {voices.length ? (
            <div role="group" aria-label={`Voice on ${callOn(model)}`} data-testid="voice-group">
              <span className="dd-gh" aria-hidden="true">Voice</span>
              {shownVoices.length ? shownVoices.map((v) => {
                const on = v.id === voiceNow?.id;
                return (
                  <button key={v.id} type="button" className={`nw-opt dd-o${on ? ' sel' : ''}`} role="option" aria-selected={on} onClick={() => chooseVoice(v.id)}>
                    <span className="chk">{on ? CHECK : null}</span><b>{v.label}</b>{v.default ? <small>default</small> : null}
                  </button>
                );
              }) : <div className="dd-empty">No voice matches.</div>}
            </div>
          ) : null}
        </>
      )}
    </div>
  ) : null;

  return (
    <>
      <Test key={slot.key} r={r} model={model} defaultModel={defaultModel} headerValues={hv} onRan={onRan} onCallOver={onCallOver}
        onBorn={(sid) => { if (handed && !live?.recording) noteFirstSid(r.h.id, sid); onBorn(sid); onRan(); }} pgOpts={pgOpts} first={first}
        resume={slot.resume} onSeen={onSeen} onPreview={onPreview} previewKey={previewKey} onLive={onLive} taskTitle={taskTitle}
        top={top} hold={hold} recording={slot.recorded || (handed ? handedRec : null)} instant={!!slot.recorded}
        onFollowUp={onFollowUp} onReplay={onReplay} memoryId={own.read?.memory?.id || ''}
        setupFirst={!!slot.recorded || (!!slot.resume && !!b && b.firstSid === slot.resume)}
        branch={slot.branch} onBranch={onBranch} taskHref={taskHref}
        brainReady={brainReady} callVoice={callVoice} voiceShown={voiceNow?.id || ''}
        onCallModel={(m, v) => { setModel((cur) => cur || m); if (v) setCallVoice((cur) => cur || v); }} onModel={onModel} away={away} />
      {modelPop}
      {headersPop}
    </>
  );
}
