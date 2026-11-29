'use client';
// Call: talking to a harness out loud, from its page's bar (setup/parts AgentHead), where this instance serves
// voice calls (voiceCall.ts useVoiceCalls). One path: the sheet opens, the browser asks for the microphone, the
// call is placed and connects, you talk, you hang up. Nothing to choose: the voice and the call's length are the
// instance's own defaults, and the sheet says the length once placing the call has answered it.
//
// Drawn as the console's sheets are (Sheet + SheetTop: the title and the close on the title row and nothing else;
// a bottom sheet on a phone): where the call stands, why it ended or failed in words, what was said and which tools
// ran, then Mute and Hang up at the right of the foot (Close and Call again once it is over). The call ends with the
// sheet whichever way it goes, the microphone with it; a click on the dimmed page or Escape does not hang up a call
// that is on, the close button does.
import { useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react';
import { Sheet, SheetTop } from '../Sheet';
import { callReducer, endWords, initialCall, stateWords, toolWords, type CallState, type Line } from './callState';
import { VoiceCall, type CallDeps } from './voiceCall';
import './call.css';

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

const inCall = (s: CallState) => s.phase !== 'ended' && s.phase !== 'failed';

function LineView({ l, name, over }: { l: Line; name: string; over: boolean }) {
  if (l.kind === 'tool') {
    const t = toolWords(l.name);
    const running = !l.done && !over;
    return (
      <li className="call-tool" data-kind="tool">
        <span className={`dot${running ? ' run' : ''}`} aria-hidden="true" />
        <span>{running ? 'Using ' : 'Used '}<b>{t.what}</b>{t.where ? <span className="call-where"> · {t.where}</span> : null}</span>
      </li>
    );
  }
  return (
    <li className={`call-said${l.kind === 'you' ? ' you' : ''}`} data-kind={l.kind}>
      <b className="call-who">{l.kind === 'you' ? 'You' : name}</b>
      <span className="call-text">{l.text}</span>
    </li>
  );
}

export function CallSheet({ harnessId, name, onClose, deps }: {
  harnessId: string;
  /** the harness's name: the title, and who is speaking in the transcript */
  name: string;
  onClose: () => void;
  /** stand-ins for the browser and the service (tests) */
  deps?: CallDeps;
}) {
  const [s, dispatch] = useReducer(callReducer, undefined, initialCall);
  const call = useRef<VoiceCall | null>(null);
  const [attempt, setAttempt] = useState(0);
  const depsRef = useRef(deps);

  // one call per attempt; it ends when the sheet goes (or the next attempt starts), the microphone with it
  useEffect(() => {
    const c = new VoiceCall(harnessId, dispatch, depsRef.current);
    call.current = c;
    void c.start();
    return () => { c.dispose(); if (call.current === c) call.current = null; };
  }, [harnessId, attempt]);

  const on = inCall(s);
  const now = useNow(s.phase === 'live');
  const over = !on;

  // the transcript follows what is said, unless it was scrolled up to read
  const log = useRef<HTMLOListElement | null>(null);
  const pinned = useRef(true);
  useLayoutEffect(() => {
    const el = log.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [s.lines]);

  const hangUp = () => call.current?.hangUp();
  const close = () => { call.current?.hangUp(); onClose(); };
  const again = () => { dispatch({ type: 'local.reset' }); pinned.current = true; setAttempt((n) => n + 1); };

  const sub = `Talk with ${name} out loud. The call is saved in its tasks.${s.maxMinutes ? ` Calls last up to ${s.maxMinutes} minutes.` : ''}`;
  const dot = s.phase === 'live' ? 'ok' : s.phase === 'failed' ? 'bad' : on ? 'run' : '';
  const empty = s.phase === 'live' ? 'Say hello. What you both say shows here.'
    : over ? 'Nothing was said.' : `What you and ${name} say shows here.`;
  const showLog = !(s.phase === 'failed' && !s.lines.length);

  return (
    <Sheet onClose={close} labelledBy="callh" describedBy="calls" className="call-sheet" busy={on} initialFocus="dialog">
      <SheetTop id="callh" title={`Call ${name}`} sub={<span id="calls">{sub}</span>} onClose={close} />
      <div className="call-state" role="status" data-testid="call-state" data-phase={s.phase}>
        <span className={`dot${dot ? ' ' + dot : ''}`} aria-hidden="true" />
        <span>{stateWords(s, now)}</span>
      </div>
      {s.error ? <p className="call-note bad" role="alert" data-testid="call-error">{s.error}</p>
        : s.phase === 'ended' ? <p className="call-note" data-testid="call-why">{endWords(s)}</p> : null}
      {showLog ? (
        <ol ref={log} className="call-log" data-testid="call-transcript" role="log" aria-label="Transcript" aria-live="off" tabIndex={0}
          onScroll={(e) => { const el = e.currentTarget; pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24; }}>
          {s.lines.length ? s.lines.map((l) => <LineView key={`${l.kind}:${l.key}`} l={l} name={name} over={over} />)
            : <li className="call-empty">{empty}</li>}
        </ol>
      ) : null}
      <div className="sheet-actions call-act">
        {on ? (
          <>
            <button type="button" className="btn" data-testid="call-mute" aria-pressed={s.muted} disabled={s.phase !== 'live'}
              onClick={() => call.current?.setMuted(!s.muted)}>{s.muted ? 'Unmute' : 'Mute'}</button>
            <button type="button" className="btn del-go" data-testid="call-hangup" onClick={hangUp}>Hang up</button>
          </>
        ) : (
          <>
            <button type="button" className="btn" data-testid="call-close" onClick={onClose}>Close</button>
            {s.retry ? <button type="button" className="btn primary" data-testid="call-again" onClick={again}>Call again</button> : null}
          </>
        )}
      </div>
    </Sheet>
  );
}
