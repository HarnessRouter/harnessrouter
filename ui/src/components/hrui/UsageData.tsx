'use client';
// Usage data (docs/usage-data.md): the notice an admin answers before anything is counted, and the sheet in the account menu
// that shows what is sent and turns it off. Closing the notice is not an answer: nothing is counted, and it comes back
// with the next page load.
import { useRef, useState } from 'react';
import { answerUsage, useUsage, type UsageView } from '@/lib/usage-data';
import { Sheet, SheetTop } from './Sheet';
import { toast } from './toast';

const DOCS = 'https://github.com/HarnessRouter/harnessrouter/blob/main/docs/usage-data.md';
const NOT_SAVED = 'Your choice could not be saved. Try again.';

function Summary({ doc, label }: { doc: Record<string, unknown>; label: string }) {
  // before there is an install ID there is none to show
  const shown = doc.install_id ? doc : { ...doc, install_id: 'a random ID, made when you choose OK' };
  return <pre className="ud-pre" tabIndex={0} aria-label={label}>{JSON.stringify(shown, null, 2)}</pre>;
}

export function UsageNotice() {
  const v = useUsage();
  const [closed, setClosed] = useState(false);
  const [see, setSee] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const ok = useRef<HTMLButtonElement | null>(null);
  if (v?.state !== 'ask' || closed) return null;
  const answer = async (on: boolean) => {
    if (busy) return;
    setBusy(true); setErr('');
    try { await answerUsage(on); } catch { setErr(NOT_SAVED); } finally { setBusy(false); }
  };
  return (
    <Sheet onClose={() => setClosed(true)} labelledBy="udnh" describedBy="udnp" className="small-sheet ud-sheet" busy={busy} initialFocus={ok}>
      <SheetTop id="udnh" title="Help improve HarnessRouter" onClose={() => setClosed(true)} />
      <p className="del-p" id="udnp">This install sends one summary a day, with no names and no content: version, task counts, which harnesses,
        providers and public models were used, and how often Console pages and main buttons were used. It never includes prompts,
        code, file names, keys, hostnames or email addresses. You can turn it off at any time under <b>Usage data</b> in the account menu.</p>
      <button type="button" className="link-q inl" aria-expanded={see} onClick={() => setSee(!see)}>{see ? 'Hide the summary' : 'See exactly what is sent'}</button>
      {see ? <Summary doc={v.next} label="The next summary" /> : null}
      {err ? <p className="kb-why" role="alert">{err}</p> : null}
      <div className="del-act">
        <button type="button" className="btn" disabled={busy} onClick={() => void answer(false)}>Turn off</button>
        <button ref={ok} type="button" className="btn primary" disabled={busy} onClick={() => void answer(true)}>OK</button>
      </div>
    </Sheet>
  );
}

function stateLine(v: UsageView): string {
  if (v.controlled_by === 'HR_USAGE_DATA' && v.preview) return 'Preview: summaries are written to the log and nothing is sent. HR_USAGE_DATA decides this.';
  if (v.controlled_by) return `Off. ${v.controlled_by} decides this.`;
  return v.state === 'on' ? 'One summary of counts a day, with no names and no content.' : 'Nothing is counted or sent.';
}

export function UsageSheet({ onClose }: { onClose: () => void }) {
  const v = useUsage();
  const [leaving, setLeaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const idRef = useRef<HTMLInputElement | null>(null);
  const copyId = async () => {
    try { await navigator.clipboard.writeText(v?.install_id || ''); toast('Copied'); }
    catch { idRef.current?.focus(); idRef.current?.select(); toast('Text selected. Press Cmd or Ctrl + C.'); }
  };
  const answer = async (on: boolean) => {
    if (busy) return;
    setBusy(true); setErr('');
    try { await answerUsage(on); setLeaving(false); } catch { setErr(NOT_SAVED); } finally { setBusy(false); }
  };
  const id = v?.install_id && !v.preview ? (
    <div className="set-f">
      <label htmlFor="udId">Install ID</label>
      <div className="keyrow"><input id="udId" ref={idRef} className="keyname plain" readOnly value={v.install_id} />
        <button type="button" className="btn" onClick={() => void copyId()}>Copy</button></div>
      <p className="set-help">{leaving ? 'Turning it off deletes this ID. Copy it first if you want us to delete what was sent.' : 'Send us this ID to have your summaries deleted.'}</p>
    </div>
  ) : null;
  return (
    <Sheet onClose={onClose} labelledBy="udh" className="small-sheet ud-sheet" busy={busy} initialFocus="dialog">
      <SheetTop id="udh" title={leaving ? 'Turn off usage data?' : 'Usage data'} onClose={onClose} />
      {!v ? <p className="del-p" role="status">Usage data could not be read just now.</p> : leaving ? (<>
        {id}
        {err ? <p className="kb-why" role="alert">{err}</p> : null}
        <div className="del-act">
          <button type="button" className="btn" disabled={busy} onClick={() => { setErr(''); setLeaving(false); }}>Cancel</button>
          <button type="button" className="btn primary" disabled={busy} onClick={() => void answer(false)}>Turn off</button>
        </div>
      </>) : (<>
        <div className="ud-row">
          <p className="set-help" id="udState">{stateLine(v)}</p>
          <button type="button" role="switch" className={`tog${v.state === 'on' ? ' on' : ''}`} aria-checked={v.state === 'on'} aria-label="Usage data"
            aria-describedby="udState" disabled={busy || !!v.controlled_by} onClick={() => { if (v.state === 'on') setLeaving(true); else void answer(true); }}>
            <i />{v.state === 'on' ? 'On' : 'Off'}</button>
        </div>
        {err ? <p className="kb-why" role="alert">{err}</p> : null}
        {v.state === 'on' ? (<>
          <div className="set-f"><span className="lbl">Next summary, so far</span><Summary doc={v.next} label="The next summary, so far" /></div>
          {v.last ? <div className="set-f"><span className="lbl">Last sent {new Date(v.last.at * 1000).toLocaleString()}</span><Summary doc={v.last.summary} label="The last summary sent" /></div> : null}
          {id}
        </>) : null}
        <a className="link-q inl" href={DOCS} target="_blank" rel="noopener noreferrer">Every field, explained ↗</a>
      </>)}
    </Sheet>
  );
}
