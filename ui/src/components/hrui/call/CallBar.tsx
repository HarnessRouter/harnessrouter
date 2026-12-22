'use client';
// Talking to a Realtime setup (Richard 11-30, 12-01): its task has no message box. In the composer's place is the
// call bar, and it IS the text composer's box (reifyui's .uac-composer), the same size and shape, so a voice task and
// a text task read as one component with different actions: a top line where the text box's words are, and the
// composer's row under it.
//
//   between calls  the top line says what the bar does ("Call Front desk", in the placeholder's quiet style); the row
//                  has the realtime model picker at its left (the text composer's own, Playground pgOpts), so each
//                  call of a task can run on its own model, and at its right, where the send button is, a round green
//                  call button: Start call.
//   calling        the green button rings (a pulse) and takes no click; the top line says Calling…, and a round red
//                  Hang up beside it lets the call go before it is answered.
//   live           the top line has the live dot, Live and how long, and the microphone's level; the row has the
//                  model the call is on, as words (no picker during a call), then Mute (neutral, pressed while muted)
//                  and Hang up (red), round as a phone has them.
//   failed         the top line says what went wrong, in words; the picker stays, so another model can be chosen,
//                  with Dismiss and, where calling again can help, Try again as the green button. A voice model with
//                  no brain model to think with (GPT-Live) is refused in the service's words, and the line has the
//                  way to the setup's Settings, where its brain model is chosen (brainFix).
//
// A question the call puts on the caller's screen (UEP #944) is the task conversation's own question card
// (setup/InputRequestCard), right above the bar as it is above a text task's box: one tap answers it, on the call, and
// the bar under it stays as it is (Mute, the typed words and Hang up never wait on it; an answer said aloud does as
// well). An answer that did not fit says why on the card; one the call took shows as answered a moment, then the card
// goes, as it does when the model asks something else in its place and when the call ends.
//
// What is said fills the conversation above as it is said (lib/conversation callFeed), drawn as a text task is.
// Hanging up brings the picker back, on the model just used, and the conversation stays: a new task's first call makes
// the task, and a call in an open task goes on in it. Nothing pops up. The round buttons are a finger's width at every
// width, their words their names and tooltips.
//
// The call is held by useVoiceCall, in the task's view (setup/Playground Test), not by the bar: the bar is drawn in
// the composer's two places (a new task's, then the conversation's foot once something is said) and moving between
// them must not end the call. Leaving the task ends it, as leaving the page does.
import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from 'react';
import type { InputReply } from '@/lib/conversation';
import { InputRequestCard } from '../setup/InputRequestCard';
import { callReducer, clock, endWords, inCall, initialCall, stateWords, type CallState, type ServerEvent } from './callState';
import { VoiceCall, type CallDeps } from './voiceCall';
import './call.css';

const IC = { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;
const PHONE_PATH = 'M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z';
// a round button's icon: a size up from the bar's 16, as a phone's call buttons carry theirs
const RIC = { ...IC, width: 20, height: 20 } as const;
const PHONE_IC = <svg {...RIC}><path d={PHONE_PATH} /></svg>;
/** the phone at the size of the composer's send arrow, for Start call beside it */
const PHONE_SM_IC = <svg {...IC}><path d={PHONE_PATH} /></svg>;
// the receiver put down
const HANG_IC = <svg {...RIC}><path d={PHONE_PATH} transform="rotate(135 12 12)" /></svg>;
const MIC_IC = <svg {...RIC}><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4" /></svg>;
const MIC_OFF_IC = <svg {...RIC}><path d="M2 2l20 20M15 9.3V5a3 3 0 0 0-5.7-1.3M9 9v2a3 3 0 0 0 5.1 2.1M19 10v1a7 7 0 0 1-1.1 3.8M5 10v1a7 7 0 0 0 11.6 5.3M12 18v4" /></svg>;
const X_IC = <svg {...RIC}><path d="M6 6l12 12M18 6L6 18" /></svg>;

/** A voice as a person reads it: its vendor's name, capitalised (marin is Marin), as the picker names it
 *  (lib/harness voiceLabel; the bar reads the call's own answer, which names the voice by its id). */
const voiceWords = (id: string) => (id ? id[0].toUpperCase() + id.slice(1) : '');

export interface VoiceCallView {
  s: CallState;
  /** starts a call: in the task the view names, or a new one */
  start: () => void;
  hangUp: () => void;
  setMuted: (m: boolean) => void;
  /** puts a failure away: Start call again */
  dismiss: () => void;
  /** the microphone's level now, 0 to 1 */
  level: () => number;
  /** words typed during the live call, sent on it; false when there is no live call to take them */
  typeText: (text: string) => boolean;
  /** the caller's answer to the question `id` on their screen, sent on the live call; false when none takes it */
  answer: (id: string, reply: InputReply, shown: string) => boolean;
}

/** One task's calls, one at a time. `sid`, `model` and `voice` are read as a call starts (the open task's, or null for
 *  a new task; the realtime model chosen for it, or '' for the setup's own; the voice chosen of that model's, or '' for
 *  the setup's own). `onPlaced` hears the task a call was placed in, the model it runs on and the voice it speaks in,
 *  `onTurn` each of its turns' live events, and `onOver` that the call is over (its task, to read again). The call
 *  ends with the view. */
export function useVoiceCall({ harnessId, sid, branchFrom, model, voice, ready, onPlaced, onTurn, onOver, deps }: {
  harnessId: string;
  sid: () => string | null;
  /** with no task: the reply a new task is branched from by the call (a branch not made yet); '' for none */
  branchFrom?: () => string;
  model?: () => string;
  voice?: () => string;
  /** what is saved before the call is placed (its brain model); it never throws */
  ready?: () => Promise<void>;
  onPlaced?: (sid: string, model: string, voice: string) => void;
  onTurn?: (ev: ServerEvent) => void;
  onOver?: (sid: string | null) => void;
  /** stand-ins for the browser and the service (tests, the screenshots' mocked call) */
  deps?: CallDeps;
}): VoiceCallView {
  const [s, dispatch] = useReducer(callReducer, undefined, initialCall);
  const call = useRef<VoiceCall | null>(null);
  const cb = useRef({ sid, branchFrom, model, voice, ready, onPlaced, onTurn, onOver, deps });
  cb.current = { sid, branchFrom, model, voice, ready, onPlaced, onTurn, onOver, deps };
  useEffect(() => () => { call.current?.dispose(); call.current = null; }, []);
  const start = useCallback(() => {
    if (call.current && !call.current.over) return;
    dispatch({ type: 'local.start' });
    const c = new VoiceCall(harnessId, (a) => {
      if (call.current !== c) return;
      dispatch(a);
      if (a.type === 'local.placed') cb.current.onPlaced?.(a.sid, a.model || '', a.voice || '');
    }, cb.current.deps, { sessionId: cb.current.sid(), model: cb.current.model?.() || null,
      ...(cb.current.branchFrom?.() ? { branchFrom: cb.current.branchFrom() } : {}),
      ...(cb.current.voice?.() ? { voice: cb.current.voice() } : {}), ready: () => cb.current.ready?.() ?? Promise.resolve(),
      onTurn: (ev) => cb.current.onTurn?.(ev) });
    call.current = c;
    void c.start();
  }, [harnessId]);
  // a call that was on and is over: the owner reads its task again, once
  const was = useRef(false);
  const on = inCall(s);
  useEffect(() => {
    const prev = was.current;
    was.current = on;
    if (prev && !on) cb.current.onOver?.(s.sid);
  }, [on, s.sid]);
  return {
    s, start,
    hangUp: useCallback(() => call.current?.hangUp(), []),
    setMuted: useCallback((m: boolean) => call.current?.setMuted(m), []),
    dismiss: useCallback(() => dispatch({ type: 'local.reset' }), []),
    level: useCallback(() => call.current?.level() ?? 0, []),
    typeText: useCallback((text: string) => call.current?.typeText(text) ?? false, []),
    answer: useCallback((id: string, reply: InputReply, shown: string) => call.current?.answer(id, reply, shown) ?? false, []),
  };
}

/** The question the call has put on the caller's screen, as the task conversation's card: answered with a tap, on the
 *  call, while the call is live (held while it reconnects, and while an answer is on its way). */
function CallQuestion({ v }: { v: VoiceCallView }) {
  const { ask, phase } = v.s;
  if (!ask || !inCall(v.s)) return null;
  const id = ask.request.id;
  return (
    <InputRequestCard key={id} request={ask.request} disabled={phase !== 'live' || ask.state !== 'open'}
      refused={ask.refused} answered={ask.state === 'answered' ? ask.shown : undefined}
      onAnswer={(reply, shown) => { v.answer(id, reply, shown); }} />
  );
}

/** The clock, ticking each second while `on`. */
function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [on]);
  return now;
}

/** The microphone's level as four bars, drawn each frame without drawing the bar again. */
function MicLevel({ level }: { level: () => number }) {
  const el = useRef<HTMLSpanElement | null>(null);
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      el.current?.style.setProperty('--lv', level().toFixed(3));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [level]);
  return <span ref={el} className="call-lv" aria-hidden="true" data-testid="call-level"><i /><i /><i /><i /></span>;
}

/** While the call is live, the rest of its top line takes typed words: Enter sends them on the call, where the model
 *  answers them aloud and the conversation shows them as the caller's (realtime.input.text). */
function TypeLine({ v }: { v: VoiceCallView }) {
  const [text, setText] = useState('');
  const send = () => { if (v.typeText(text)) setText(''); };
  return (
    <input className="call-type" data-testid="call-type" type="text" value={text} placeholder="Type while you talk…"
      aria-label="Type a message to the call" maxLength={4000} autoComplete="off"
      onChange={(e) => setText(e.target.value)}
      onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
  );
}

/** A call's ending the caller should know of, in a sentence: not their own hang-up, nor a lost connection (that is
 *  said in the bar, with Try again). '' for none. */
export function callNotice(s: CallState): string {
  return s.phase === 'ended' && s.ending !== 'lost' ? endWords(s) : '';
}

/** Whether the call bar has something of the call's to show: a call placed or on, or one that failed and has not been
 *  put away. Otherwise the task's place is the text composer, with Start call beside its send (StartCallButton). */
export function callShowing(s: CallState): boolean {
  return inCall(s) || s.phase === 'failed' || (s.phase === 'ended' && s.ending === 'lost');
}

/** Start call, for the text composer's row between calls: the same button the call bar has. */
export function StartCallButton({ v, disabled }: { v: VoiceCallView; disabled?: boolean }) {
  return (
    <button id="call-start" type="button" className="uac-send call-go" data-testid="call-start" aria-label="Start call" title="Start call"
      disabled={disabled} onClick={() => v.start()}>{PHONE_SM_IC}</button>
  );
}

export function CallBar({ v, off, picker, model, voice, hint, brainFix }: {
  v: VoiceCallView;
  /** this instance takes no calls: said in the bar's place */
  off?: boolean;
  /** the realtime model picker (the text composer's own), at the row's left between calls */
  picker?: ReactNode;
  /** the model a call is being placed on, said in the row until placing it answers with the call's own */
  model?: string;
  /** the voice it is being placed in, said beside the model the same way */
  voice?: string;
  /** the top line between calls, where a text task's box has its placeholder: what the bar does ("Call Front desk") */
  hint?: string;
  /** the way to where the setup's brain model is chosen (its Settings), said after a call refused for want of one */
  brainFix?: ReactNode;
}) {
  const { s } = v;
  const on = inCall(s);
  const live = s.phase === 'live';
  const now = useNow(live);
  // the focus follows the action: Start call to Hang up as the call starts, and back as it ends
  const want = useRef<'hang' | 'start' | null>(null);
  const hangRef = useRef<HTMLButtonElement | null>(null);
  const startRef = useRef<HTMLButtonElement | null>(null);
  const failed = s.phase === 'failed' || (s.phase === 'ended' && s.ending === 'lost');
  useEffect(() => {
    if (want.current === 'hang' && on) { hangRef.current?.focus(); want.current = null; }
    else if (want.current && !on) { startRef.current?.focus(); want.current = null; }
  }, [on, failed]);
  const start = () => { want.current = 'hang'; v.start(); };

  if (off && !on) {
    return <div className="readonly call-off" data-testid="call-off"><span>Calls are turned off on this instance.</span></div>;
  }
  let top: ReactNode, left: ReactNode, right: ReactNode;
  if (on) {
    const answered = live || s.phase === 'reconnecting';
    const m = s.model || model || '';
    const said = voiceWords(s.voice || voice || '');
    top = (
      <>
        <span className={`dot ${live && !s.muted ? 'ok' : live ? '' : 'run'}`} aria-hidden="true" />
        <span className="call-st" role="status" data-testid="call-state">{stateWords(s)}</span>
        {live ? <span className="call-clock" data-testid="call-clock">{clock(now - (s.liveAt ?? now))}</span> : null}
        {live && !s.muted ? <MicLevel level={v.level} /> : null}
        {live ? <TypeLine v={v} /> : null}
      </>
    );
    // the model the call is on, where the picker is between calls: its words, in the picker's own place and type
    left = m ? (
      <div className="pg-opts in-bar call-on-model">
        <span className="nw-pk" data-testid="call-model" title={`This call is on ${m}${said ? `, in the voice ${said}` : ''}`}><b className="mono">{m}</b>
          {said ? <span data-testid="call-voice">{`·\u00a0${said}`}</span> : null}</span>
      </div>
    ) : null;
    // until the call is answered the only action is Hang up: the top line says what is happening ("Calling…"), and
    // no second button sits beside it (a green one by the red reads as answer or decline, a call coming in)
    right = (
      <>
        {answered ? (
          <button type="button" className="call-c neutral" data-testid="call-mute" aria-pressed={s.muted}
            aria-label={s.muted ? 'Unmute' : 'Mute'} title={s.muted ? 'Unmute' : 'Mute'} disabled={!live}
            onClick={() => v.setMuted(!s.muted)}>{s.muted ? MIC_OFF_IC : MIC_IC}</button>
        ) : null}
        <button ref={hangRef} type="button" className="call-c end" data-testid="call-hangup" aria-label="Hang up" title="Hang up"
          onClick={() => { want.current = 'start'; v.hangUp(); }}>{HANG_IC}</button>
      </>
    );
  } else if (failed) {
    top = (
      <span className="call-err" role="alert" data-testid="call-error">{s.phase === 'failed' ? s.error : endWords(s)}
        {s.phase === 'failed' && s.fix === 'brain' && brainFix ? <>{' '}{brainFix}</> : null}</span>
    );
    left = picker;
    right = (
      <>
        <button ref={s.retry ? undefined : startRef} type="button" className="call-c neutral" data-testid="call-dismiss" aria-label="Dismiss" title="Dismiss"
          onClick={v.dismiss}>{X_IC}</button>
        {s.retry ? (
          <button ref={startRef} type="button" className="call-c go" data-testid="call-again" aria-label="Try again" title="Try again" onClick={start}>{PHONE_IC}</button>
        ) : null}
      </>
    );
  } else {
    top = <span className="call-hint" data-testid="call-hint">{hint || 'Start a call'}</span>;
    left = picker;
    right = (
      <button ref={startRef} id="call-start" type="button" className="call-c go" data-testid="call-start" aria-label="Start call" title="Start call"
        onClick={start}>{PHONE_IC}</button>
    );
  }
  const note = !on && !failed ? callNotice(s) : '';
  return (
    <>
      {note ? <div className="uac-notice" role="status" data-testid="call-why">{note}</div> : null}
      <CallQuestion v={v} />
      <div className={`uac-composer call-bar${failed ? ' is-error' : ''}`} role="group" aria-label="Call" data-testid="call-bar" data-phase={s.phase}>
        <div className="call-top">{top}</div>
        <div className="uac-composer-row call-row">{left}<span className="uac-composer-sp" />{right}</div>
      </div>
    </>
  );
}
