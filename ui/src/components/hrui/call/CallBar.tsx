'use client';
// Talking to a Realtime setup (Richard 11-30): its task has no message box. In the composer's place, at its width,
// is one action, Start call; while a call is on, the same place is the call bar: where the call stands (Connecting…,
// then Live and how long), the microphone's level, Mute, and Hang up. What is said fills the conversation above as
// it is said (lib/conversation callFeed), drawn as a text task is. Hanging up brings Start call back, and the
// conversation stays: a new task's first call makes the task, and Start call in an open task goes on in it.
//
// Errors are said in the bar itself, in words (the microphone refused, the call refused, the connection lost), with
// Try again where calling again can help; nothing pops up. On a phone, Mute and Hang up are icons, their words kept
// as their names and tooltips.
//
// The call is held by useVoiceCall, in the task's view (setup/Playground Test), not by the bar: the bar is drawn in
// the composer's two places (a new task's, then the conversation's foot once something is said) and moving between
// them must not end the call. Leaving the task ends it, as leaving the page does.
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { callReducer, clock, endWords, inCall, initialCall, stateWords, type CallState, type ServerEvent } from './callState';
import { VoiceCall, type CallDeps } from './voiceCall';
import './call.css';

const IC = { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;
const PHONE_PATH = 'M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z';
export const PHONE_IC = <svg {...IC}><path d={PHONE_PATH} /></svg>;
// the receiver put down
const HANG_IC = <svg {...IC}><path d={PHONE_PATH} transform="rotate(135 12 12)" /></svg>;
const MIC_IC = <svg {...IC}><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4" /></svg>;
const MIC_OFF_IC = <svg {...IC}><path d="M2 2l20 20M15 9.3V5a3 3 0 0 0-5.7-1.3M9 9v2a3 3 0 0 0 5.1 2.1M19 10v1a7 7 0 0 1-1.1 3.8M5 10v1a7 7 0 0 0 11.6 5.3M12 18v4" /></svg>;
const X_IC = <svg {...IC}><path d="M6 6l12 12M18 6L6 18" /></svg>;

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
}

/** One task's calls, one at a time. `sid` is read as a call starts (the open task's, or null for a new task).
 *  `onPlaced` hears the task a call was placed in, `onTurn` each of its turns' live events, and `onOver` that the
 *  call is over (its task, to read again). The call ends with the view. */
export function useVoiceCall({ harnessId, sid, onPlaced, onTurn, onOver, deps }: {
  harnessId: string;
  sid: () => string | null;
  onPlaced?: (sid: string) => void;
  onTurn?: (ev: ServerEvent) => void;
  onOver?: (sid: string | null) => void;
  /** stand-ins for the browser and the service (tests, the screenshots' mocked call) */
  deps?: CallDeps;
}): VoiceCallView {
  const [s, dispatch] = useReducer(callReducer, undefined, initialCall);
  const call = useRef<VoiceCall | null>(null);
  const cb = useRef({ sid, onPlaced, onTurn, onOver, deps });
  cb.current = { sid, onPlaced, onTurn, onOver, deps };
  useEffect(() => () => { call.current?.dispose(); call.current = null; }, []);
  const start = useCallback(() => {
    if (call.current && !call.current.over) return;
    dispatch({ type: 'local.start' });
    const c = new VoiceCall(harnessId, (a) => {
      if (call.current !== c) return;
      dispatch(a);
      if (a.type === 'local.placed') cb.current.onPlaced?.(a.sid);
    }, cb.current.deps, { sessionId: cb.current.sid(), onTurn: (ev) => cb.current.onTurn?.(ev) });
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
  };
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

/** A call's ending the caller should know of, in a sentence: not their own hang-up, nor a lost connection (that is
 *  said in the bar, with Try again). '' for none. */
export function callNotice(s: CallState): string {
  return s.phase === 'ended' && s.ending !== 'lost' ? endWords(s) : '';
}

export function CallBar({ v, off }: {
  v: VoiceCallView;
  /** this instance takes no calls: said in the bar's place */
  off?: boolean;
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
  if (on) {
    return (
      <div className="uac-composer call-bar" role="group" aria-label="Call" data-testid="call-bar" data-phase={s.phase}>
        <div className="uac-composer-row">
          <span className={`dot ${live && !s.muted ? 'ok' : live ? '' : 'run'}`} aria-hidden="true" />
          <span className="call-st" role="status" data-testid="call-state">{stateWords(s)}</span>
          {live ? <span className="call-clock" data-testid="call-clock">{clock(now - (s.liveAt ?? now))}</span> : null}
          {live && !s.muted ? <MicLevel level={v.level} /> : null}
          <span className="uac-composer-sp" />
          <button type="button" className="btn small call-b" data-testid="call-mute" aria-pressed={s.muted}
            aria-label={s.muted ? 'Unmute' : 'Mute'} title={s.muted ? 'Unmute' : 'Mute'} disabled={!live}
            onClick={() => v.setMuted(!s.muted)}>{s.muted ? MIC_OFF_IC : MIC_IC}<span className="call-l">{s.muted ? 'Unmute' : 'Mute'}</span></button>
          <button ref={hangRef} type="button" className="btn small del-go call-b" data-testid="call-hangup" aria-label="Hang up" title="Hang up"
            onClick={() => { want.current = 'start'; v.hangUp(); }}>{HANG_IC}<span className="call-l">Hang up</span></button>
        </div>
      </div>
    );
  }
  if (failed) {
    const said = s.phase === 'failed' ? s.error : endWords(s);
    return (
      <div className="uac-composer call-bar is-error" data-testid="call-bar" data-phase={s.phase}>
        <div className="uac-composer-row">
          <span className="dot bad" aria-hidden="true" />
          <span className="call-err" role="alert" data-testid="call-error">{said}</span>
          <span className="uac-composer-sp" />
          {s.retry ? (
            <button ref={startRef} type="button" className="btn small primary call-b" data-testid="call-again" onClick={start}>Try again</button>
          ) : null}
          <button ref={s.retry ? undefined : startRef} type="button" className="icon-btn call-x" data-testid="call-dismiss" aria-label="Dismiss" title="Dismiss"
            onClick={v.dismiss}>{X_IC}</button>
        </div>
      </div>
    );
  }
  const note = callNotice(s);
  return (
    <>
      {note ? <div className="uac-notice" role="status" data-testid="call-why">{note}</div> : null}
      <button ref={startRef} id="call-start" type="button" className="btn primary call-start" data-testid="call-start" onClick={start}>
        {PHONE_IC}<span>Start call</span>
      </button>
    </>
  );
}
