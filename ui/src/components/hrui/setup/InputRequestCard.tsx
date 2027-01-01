// The question a task ended on (Tasks 3.2, UEP #944), answered as one input_response. Above the composer, which
// stays: a message written there instead passes the question over. A `secret` is typed here because the composer's
// text enters the conversation, and this doesn't.
//
// One card for every kind (Richard's reference, 12-19: Claude.ai's question form): a status chip, the title, the
// question in bold with its helper line, then its answer: lettered rows for a single choice (a click answers and moves
// on), checkbox rows for a multiple one, a text box, a number with its range, a password field. A form's questions
// are answered one at a time, with a pager between them that keeps every answer, and sent once, after the last, as
// `answers` by question id (a skipped one is null). The thread shows a short summary as the person's message: the
// answer's labels, never an option id, and never a secret.
//
// It knows nothing of where the question came from or where the answer goes: it takes the item and hands back
// `{answer}` or `{answers}` (with the summary), so a task's conversation sends it as an input_response and a call can
// send the same as its realtime.input_response (call/CallBar.tsx). A call also hands it back what became of the
// answer: `refused` (it did not fit: the words go under the question the refusal names, as an out-of-range number's
// do, and the question stands), and `answered` (taken: the card says so, with the summary, and offers nothing more).
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { TextWithFormulas } from '@/components/formula/Formula';
import type { InputAnswer, InputOption, InputQuestion, InputReply, InputRequest } from '@/lib/conversation';
import './input-request.css';

/** One question as the card shows it: a form's own (with its id), or a single request's (id ''). */
export type CardQuestion = InputQuestion & { id: string };
type Kind = 'choice' | 'confirm' | 'free_text' | 'secret' | 'number';

/** What the person has entered for one question, before it is sent. */
interface Draft {
  /** chosen option ids */
  sel: string[];
  /** their own words (allow_other) */
  other: string;
  /** their own words are (part of) the answer */
  otherOn: boolean;
  /** the "Something else" row has been opened into a text box */
  open: boolean;
  /** free_text, secret, number */
  text: string;
}
/** What a person has entered on a card, for a card that comes back after its answer did not go through. */
export interface Entered { at: number; drafts: Record<string, Draft>; skipped: Record<string, boolean> }
const EMPTY: Draft = { sel: [], other: '', otherOn: false, open: false, text: '' };

const isForm = (r: InputRequest) => r.kind === 'form' && Array.isArray(r.questions) && r.questions.length > 0;

/** The questions a request asks, in order: a form's, or the request itself. */
export function questionsOf(r: InputRequest): CardQuestion[] {
  return isForm(r) ? r.questions!.map((q, i) => ({ ...q, id: q.id || `q${i + 1}` })) : [{ ...r, id: '' }];
}

/** The kind the card draws: a kind it does not know is a choice when it has options, else answered in words. */
export function kindOf(q: InputQuestion): Kind {
  const k = q.kind;
  if (k === 'confirm' || k === 'secret' || k === 'number' || k === 'free_text') return k;
  return q.options?.length ? 'choice' : 'free_text';
}

/** A choice's options; a confirm with none is Yes or No. */
export function choicesOf(q: InputQuestion): InputOption[] {
  if (q.options?.length) return q.options;
  return q.kind === 'confirm' ? [{ id: 'yes', label: 'Yes' }, { id: 'no', label: 'No' }] : [];
}

const fin = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n);

/** A number question's range as a short line ("1–10", "1 or more", "Up to 10"), or '' when it has none. */
export function rangeOf(q: InputQuestion): string {
  if (fin(q.min) && fin(q.max)) return `${q.min}–${q.max}`;
  if (fin(q.min)) return `${q.min} or more`;
  if (fin(q.max)) return `Up to ${q.max}`;
  return '';
}

/** The number typed, when it is one inside the question's range. */
export function numberOf(q: InputQuestion, text: string): number | undefined {
  const t = text.trim();
  if (!t) return undefined;
  const n = Number(t);
  if (!Number.isFinite(n)) return undefined;
  if (fin(q.min) && n < q.min) return undefined;
  if (fin(q.max) && n > q.max) return undefined;
  return n;
}

/** The answer a draft makes, or undefined while it makes none yet. */
function valueOf(q: InputQuestion, d: Draft): InputAnswer | undefined {
  const own = d.other.trim();
  switch (kindOf(q)) {
    case 'choice':
      if (q.multiple) {
        const v = [...d.sel, ...(q.allow_other && d.otherOn && own ? [own] : [])];
        return v.length ? v : undefined;
      }
      if (q.allow_other && d.otherOn) return own || undefined;
      return d.sel[0];
    case 'confirm': return d.sel[0];
    case 'number': return numberOf(q, d.text);
    default: return d.text.trim() || undefined;
  }
}

/** What is sent: `answer` for a single question, `answers` by question id for a form (null = skipped). */
export function replyOf(r: InputRequest, drafts: Record<string, Draft | undefined>, skipped: Record<string, boolean | undefined>): InputReply {
  const qs = questionsOf(r);
  const v = (q: CardQuestion) => (skipped[q.id] ? null : valueOf(q, drafts[q.id] || EMPTY) ?? null);
  if (!isForm(r)) return { answer: v(qs[0]) };
  return { answers: Object.fromEntries(qs.map((q) => [q.id, v(q)])) };
}

/** An answer in words: option labels (never ids), the person's own words as written, a number. */
function wordsOf(q: InputQuestion, v: InputAnswer): string {
  if (v === null) return 'Skipped';
  const opts = choicesOf(q);
  const one = (x: string | number) => (typeof x === 'number' ? String(x) : opts.find((o) => o.id === x)?.label ?? x);
  return Array.isArray(v) ? v.map(one).join(', ') : one(v);
}

/** What the thread shows as the person's message: the answer for a single question ("Answer sent privately" for a
 *  secret), and for a form one line per question, "its name: the answer", with Skipped and "sent privately". */
export function shownOf(r: InputRequest, reply: InputReply): string {
  const qs = questionsOf(r);
  if ('answer' in reply) {
    const q = qs[0];
    if (reply.answer !== null && kindOf(q) === 'secret') return 'Answer sent privately';
    return wordsOf(q, reply.answer);
  }
  return qs.map((q) => {
    const v = reply.answers[q.id] ?? null;
    const said = v !== null && kindOf(q) === 'secret' ? 'sent privately' : wordsOf(q, v);
    return `${(q.header || q.prompt).trim()}: ${said}`;
  }).join('\n');
}

/** Whether the question can no longer be answered. `now` is in seconds, as `expires_at` is. */
export function requestExpired(r: InputRequest, now: number = Date.now() / 1000): boolean {
  return r.closed === 'expired' || (typeof r.expires_at === 'number' && r.expires_at <= now);
}

/** A's letter, B's, … (a 27th option and after: its number). */
const letter = (i: number) => (i < 26 ? String.fromCharCode(65 + i) : String(i + 1));

const CHECK = <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.4} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>;
const TICK = <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={3.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>;
const PREV = <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6" /></svg>;
const NEXT = <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>;
const ARROW = <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>;

/** The form question a refusal's `param` names ("answers.q2", "input[0].answers.q2"), or '' when it names none. */
export function refusedQuestion(r: InputRequest, param: string): string {
  if (!isForm(r) || !param) return '';
  const ids = new Set(questionsOf(r).map((q) => q.id));
  return param.split(/[^A-Za-z0-9_-]+/).find((p) => ids.has(p)) || '';
}

export function InputRequestCard({ request, disabled, onAnswer, entered, refused, answered }: {
  request: InputRequest;
  disabled?: boolean;
  /** `reply` goes to the server in the input_response; `shown` is what the thread shows as the person's message. */
  onAnswer: (reply: InputReply, shown: string, entered: Entered) => void;
  /** what was entered before, when the answer did not go through (never a secret) */
  entered?: Entered;
  /** the answer was not taken: the words to show, and the field the refusal named, if any; the question still stands */
  refused?: { message: string; param?: string } | null;
  /** the answer was taken: the card says so, with the answer in words (shownOf; '' to say only that) */
  answered?: string;
}) {
  const uid = useId();
  const qs = questionsOf(request);
  const form = isForm(request);
  const [at, setAt] = useState(entered?.at ?? 0);
  const [drafts, setDrafts] = useState<Record<string, Draft>>(entered?.drafts ?? {});
  const [skipped, setSkipped] = useState<Record<string, boolean>>(entered?.skipped ?? {});
  // the refusal the person has since changed their answer after: its words are put away
  const [settled, setSettled] = useState<object | null>(null);
  const body = useRef<HTMLDivElement | null>(null);
  // where focus goes once the next render has drawn it: the new question's first control, or the own-words box
  const focusTo = useRef<'' | 'question' | 'other'>('');
  useEffect(() => {
    const want = focusTo.current;
    if (!want || !body.current) return;
    focusTo.current = '';
    // in this order: a list of choices' row Tab lands on, a field, else the first row
    const find = (sel: string) => body.current?.querySelector<HTMLElement>(sel) || null;
    const el = want === 'other' ? find('[data-ir-own]') : find('[data-ir-row][tabindex="0"]') || find('[data-ir-field]') || find('[data-ir-row]');
    el?.focus();
  });
  // a refusal that names one of a form's questions brings that question back, to answer again
  const refusedId = refused ? refusedQuestion(request, refused.param || '') : '';
  useEffect(() => {
    if (!refusedId) return;
    const k = qs.findIndex((x) => x.id === refusedId);
    if (k >= 0) { focusTo.current = 'question'; setAt(k); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refused]);

  if (request.closed === 'gone') {
    return <div className="input-request" role="status"><div className="ir-card"><p className="ir-note">This question is no longer open. Write a message to go on.</p></div></div>;
  }
  if (answered !== undefined) {
    // taken: what was asked, and the answer in words; nothing more to press
    const title = request.title && request.title !== request.prompt ? request.title : '';
    return (
      <div className="input-request">
        <p className="ir-chip ok" role="status"><i aria-hidden="true" />Answered</p>
        <div className="ir-card">
          <div className="ir-body">
            {title ? <p className="ir-title"><TextWithFormulas>{title}</TextWithFormulas></p> : null}
            <p className="ir-q"><TextWithFormulas>{request.prompt}</TextWithFormulas></p>
            {answered ? <p className="ir-said"><TextWithFormulas>{answered}</TextWithFormulas></p> : null}
          </div>
        </div>
      </div>
    );
  }

  if (requestExpired(request)) {
    return <div className="input-request" role="status"><div className="ir-card"><p className="ir-note">This question has expired. Write a message to go on.</p></div></div>;
  }

  const n = qs.length;
  const i = Math.min(at, n - 1);
  const q = qs[i];
  const kind = kindOf(q);
  const d = drafts[q.id] || EMPTY;
  const last = i === n - 1;
  const ready = valueOf(q, d) !== undefined;
  const ids = { title: `${uid}t`, prompt: `${uid}p`, desc: `${uid}d`, range: `${uid}r` };
  // the refusal's words, under the question it names (any question, when it names none), until the answer is changed
  const refusedHere = refused && refused !== settled && (!refusedId || refusedId === q.id)
    ? refused.message.trim() || 'That answer didn’t fit. Try another.' : '';

  /** Change this question's draft; an edit takes back a skip, and puts a refusal's words away. */
  const edit = (patch: Partial<Draft>) => {
    setDrafts((all) => ({ ...all, [q.id]: { ...(all[q.id] || EMPTY), ...patch } }));
    if (skipped[q.id]) setSkipped((s) => ({ ...s, [q.id]: false }));
    if (refusedHere && refused) setSettled(refused);
  };
  const go = (k: number) => { focusTo.current = 'question'; setAt(Math.max(0, Math.min(n - 1, k))); };
  const submit = (ds: Record<string, Draft>, sk: Record<string, boolean>) => {
    const reply = replyOf(request, ds, sk);
    // a secret is not kept once it is sent, here or for a card that comes back
    const kept = Object.fromEntries(Object.entries(ds).map(([k, v]) => [k, kindOf(qs.find((x) => x.id === k) || q) === 'secret' ? { ...v, text: '' } : v]));
    onAnswer(reply, shownOf(request, reply), { at: i, drafts: kept, skipped: sk });
    setDrafts(kept);
  };
  /** On to the next question, or, after the last, send them all. */
  const advance = (ds: Record<string, Draft>, sk: Record<string, boolean>) => {
    if (last) submit(ds, sk); else go(i + 1);
  };
  const primary = () => {
    if (disabled || !ready) return;
    const sk = { ...skipped, [q.id]: false };
    setSkipped(sk);
    advance(drafts, sk);
  };
  const skip = () => {
    if (disabled) return;
    const sk = { ...skipped, [q.id]: true };
    setSkipped(sk);
    advance(drafts, sk);
  };
  /** A single choice: the option is the answer, and the card moves on. */
  const pick = (id: string) => {
    if (disabled) return;
    const ds = { ...drafts, [q.id]: { ...d, sel: [id], otherOn: false } };
    const sk = { ...skipped, [q.id]: false };
    setDrafts(ds); setSkipped(sk);
    advance(ds, sk);
  };
  const toggle = (id: string) => edit({ sel: d.sel.includes(id) ? d.sel.filter((x) => x !== id) : [...d.sel, id] });
  const openOwn = () => { focusTo.current = 'other'; edit(q.multiple ? { open: true, otherOn: true } : { open: true, otherOn: true, sel: [] }); };

  const opts = choicesOf(q);
  const own = (kind === 'choice' && !!q.allow_other);
  const ownText = d.other.trim();
  const count = d.sel.length + (own && d.otherOn && ownText ? 1 : 0);

  // ↑/↓ move between the rows; letters pick a single choice's row. A yes or no takes no letter: it can approve something
  // that can't be undone, so it is answered by a click, or Enter or Space on the row in focus, never by a stray key
  const rowKeys = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const rows = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[data-ir-row]'));
    const k = rows.findIndex((r) => r === e.target || r.contains(e.target as Node));
    if (k < 0) return;
    e.preventDefault();
    rows[Math.max(0, Math.min(rows.length - 1, k + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus();
  };
  const cardKeys = (e: KeyboardEvent<HTMLFormElement>) => {
    const t = e.target as HTMLElement;
    if (disabled || e.metaKey || e.ctrlKey || e.altKey || t.tagName === 'INPUT' || t.tagName === 'TEXTAREA') return;
    if (kind !== 'choice' || q.multiple) return;
    if (!/^[a-z]$/i.test(e.key)) return;
    const k = e.key.toLowerCase().charCodeAt(0) - 97;
    if (k < opts.length) { e.preventDefault(); pick(opts[k].id); } else if (own && k === opts.length) { e.preventDefault(); openOwn(); }
  };

  let answer: ReactNode;
  if (kind === 'choice' && q.multiple) {
    answer = (
      <div className="ir-rows" role="group" aria-labelledby={ids.prompt} onKeyDown={rowKeys}>
        {opts.map((o) => {
          const on = d.sel.includes(o.id);
          return (
            <button key={o.id} type="button" role="checkbox" aria-checked={on} data-ir-row className={`ir-row${on ? ' on' : ''}`}
              disabled={disabled} onClick={() => toggle(o.id)}>
              <span className={`ir-box${on ? ' on' : ''}`} aria-hidden="true">{on ? TICK : null}</span>
              <span className="ir-lbl"><span className="ir-name"><TextWithFormulas>{o.label}</TextWithFormulas></span>{o.description ? <span className="ir-sub"><TextWithFormulas>{o.description}</TextWithFormulas></span> : null}</span>
            </button>
          );
        })}
        {own ? (d.open ? (
          <div className={`ir-row ir-own${d.otherOn && ownText ? ' on' : ''}`}>
            <button type="button" role="checkbox" aria-checked={d.otherOn && !!ownText} aria-label="Something else" className="ir-boxbtn"
              disabled={disabled} onClick={() => { if (!ownText) { focusTo.current = 'other'; edit({ otherOn: true }); } else edit({ otherOn: !d.otherOn }); }}>
              <span className={`ir-box${d.otherOn && ownText ? ' on' : ''}`} aria-hidden="true">{d.otherOn && ownText ? TICK : null}</span>
            </button>
            <input data-ir-row data-ir-own className="ir-own-in" value={d.other} placeholder="Type your own answer" aria-label="Something else: your own answer"
              autoComplete="off" disabled={disabled} onChange={(e) => edit({ other: e.target.value, otherOn: !!e.target.value.trim() })} />
          </div>
        ) : (
          <button type="button" role="checkbox" aria-checked={false} data-ir-row className="ir-row" disabled={disabled} onClick={openOwn}>
            <span className="ir-box" aria-hidden="true" />
            <span className="ir-lbl"><span className="ir-name ir-muted">Something else</span></span>
          </button>
        )) : null}
      </div>
    );
  } else if (kind === 'choice' || kind === 'confirm') {
    const chosen = own && d.otherOn ? '' : d.sel[0] || '';
    // the row Tab lands on: the chosen one, else the first (↑/↓ move from there)
    const tabTo = chosen ? opts.findIndex((o) => o.id === chosen) : own && d.otherOn ? -1 : 0;
    answer = (
      <div className="ir-rows" role="radiogroup" aria-labelledby={ids.prompt} onKeyDown={rowKeys}>
        {opts.map((o, k) => {
          const on = o.id === chosen;
          return (
            <button key={o.id} type="button" role="radio" aria-checked={on} data-ir-row tabIndex={k === tabTo ? 0 : -1}
              className={`ir-row${on ? ' on' : ''}`} disabled={disabled} onClick={() => pick(o.id)}>
              {kind === 'choice' ? <span className="ir-key" aria-hidden="true">{letter(k)}</span> : null}
              <span className="ir-lbl"><span className="ir-name"><TextWithFormulas>{o.label}</TextWithFormulas></span>{o.description ? <span className="ir-sub"><TextWithFormulas>{o.description}</TextWithFormulas></span> : null}</span>
              {on ? <span className="ir-tick">{CHECK}</span> : null}
            </button>
          );
        })}
        {own ? (d.open ? (
          <div className={`ir-row ir-own${d.otherOn && ownText ? ' on' : ''}`}>
            <span className="ir-key" aria-hidden="true">{letter(opts.length)}</span>
            <input data-ir-row data-ir-own className="ir-own-in" value={d.other} placeholder="Type your own answer" aria-label="Something else: your own answer"
              tabIndex={tabTo < 0 ? 0 : -1} autoComplete="off" disabled={disabled}
              onChange={(e) => edit({ other: e.target.value, otherOn: true, sel: [] })} />
            {d.otherOn && ownText ? <span className="ir-tick">{CHECK}</span> : null}
          </div>
        ) : (
          <button type="button" role="radio" aria-checked={false} data-ir-row tabIndex={-1} className="ir-row" disabled={disabled} onClick={openOwn}>
            <span className="ir-key" aria-hidden="true">{letter(opts.length)}</span>
            <span className="ir-lbl"><span className="ir-name ir-muted">Something else</span></span>
          </button>
        )) : null}
      </div>
    );
  } else if (kind === 'number') {
    const range = rangeOf(q);
    const bad = !!d.text.trim() && !ready;
    const step = fin(q.step) && q.step > 0 ? q.step : 1;
    const whole = Number.isInteger(step) && (!fin(q.min) || Number.isInteger(q.min));
    const places = (String(step).split('.')[1] || '').length;
    const nudge = (dir: 1 | -1) => {
      const cur = Number(d.text.trim());
      let next = d.text.trim() && Number.isFinite(cur) ? cur + dir * step : fin(q.min) ? q.min : fin(q.max) ? q.max : 0;
      if (fin(q.min)) next = Math.max(q.min, next);
      if (fin(q.max)) next = Math.min(q.max, next);
      edit({ text: String(+next.toFixed(places)) });
    };
    const shown = numberOf(q, d.text);
    // a refusal of the number takes the range's line, as a number out of range does; one that says nothing about it stays its own line
    const said = refused?.param ? refusedHere : '';
    const wrong = bad || !!said;
    answer = (
      <div className="ir-field">
        <input data-ir-field className="ir-in" type="text" inputMode={whole && !(fin(q.min) && q.min < 0) ? 'numeric' : 'decimal'} role="spinbutton"
          aria-labelledby={ids.prompt} aria-describedby={range || wrong ? ids.range : undefined} aria-invalid={wrong || undefined}
          aria-valuemin={fin(q.min) ? q.min : undefined} aria-valuemax={fin(q.max) ? q.max : undefined} aria-valuenow={shown}
          value={d.text} placeholder={q.placeholder} autoComplete="off" disabled={disabled}
          onChange={(e) => edit({ text: e.target.value })}
          onKeyDown={(e) => { if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); nudge(e.key === 'ArrowUp' ? 1 : -1); } }} />
        {range || wrong ? (
          <p className={`ir-hint${wrong ? ' bad' : ''}`} id={ids.range} role={!bad && said ? 'alert' : undefined}>
            {bad ? (fin(q.min) && fin(q.max) ? `Enter a number from ${q.min} to ${q.max}.` : fin(q.min) ? `Enter a number, ${q.min} or more.` : fin(q.max) ? `Enter a number, up to ${q.max}.` : 'Enter a number.') : said || range}
          </p>
        ) : null}
      </div>
    );
  } else if (kind === 'secret') {
    answer = (
      <div className="ir-field">
        <input data-ir-field className="ir-in" type="password" aria-labelledby={ids.prompt} value={d.text} placeholder={q.placeholder || 'Your answer stays private'}
          autoComplete="off" spellCheck={false} disabled={disabled} onChange={(e) => edit({ text: e.target.value })} />
        <p className="ir-hint">Only this task can use it. It isn&apos;t saved or shown in the conversation, unless the agent repeats it.</p>
      </div>
    );
  } else {
    answer = (
      <textarea data-ir-field className="ir-text" rows={3} aria-labelledby={ids.prompt} value={d.text} placeholder={q.placeholder}
        disabled={disabled} onChange={(e) => edit({ text: e.target.value })}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
          e.preventDefault();
          primary();
        }} />
    );
  }

  // Next on any question but the last; on the last, Submit (an arrow under a box of words)
  const words = kind === 'free_text' || kind === 'secret' || kind === 'number';
  // a form sent without a title or words of its own carries its questions in a row as its prompt: they stand below anyway
  const inARow = qs.map((x) => x.prompt.split('\n', 1)[0].trim()).join('; ');
  const head = form ? request.title || (request.prompt === inARow ? '' : request.prompt) : request.title;
  return (
    <div className="input-request">
      <p className="ir-chip" role="status"><i aria-hidden="true" />Asking a question</p>
      <form className="ir-card" aria-labelledby={head ? ids.title : undefined} aria-label={head ? undefined : 'Answer the question'} onKeyDown={cardKeys}
        onSubmit={(e) => { e.preventDefault(); primary(); }}>
        <div className="ir-body" ref={body}>
          {head ? <p className="ir-title" id={ids.title}><TextWithFormulas>{head}</TextWithFormulas></p> : null}
          <p className="ir-q" id={ids.prompt}><TextWithFormulas>{q.prompt}</TextWithFormulas></p>
          {q.description ? <p className="ir-desc" id={ids.desc}><TextWithFormulas>{q.description}</TextWithFormulas></p> : null}
          {answer}
          {refusedHere && (kind !== 'number' || !refused?.param) ? <p className="ir-hint bad ir-refused" role="alert">{refusedHere}</p> : null}
        </div>
        <div className="ir-foot">
          {form || (kind === 'choice' && q.multiple) ? (
            <div className="ir-foot-l">
              {form ? (
                <div className="ir-pager" role="group" aria-label="Questions">
                  <button type="button" className="icon-btn sm" aria-label="Previous question" disabled={i === 0} onClick={() => go(i - 1)}>{PREV}</button>
                  <span className="ir-of" aria-live="polite">{i + 1} of {n}</span>
                  <button type="button" className="icon-btn sm" aria-label="Next question" disabled={last} onClick={() => go(i + 1)}>{NEXT}</button>
                </div>
              ) : null}
              {kind === 'choice' && q.multiple ? <span className="ir-count">{count} selected</span> : null}
            </div>
          ) : null}
          <div className="ir-acts">
            <button type="button" className="btn small ir-skip" disabled={disabled} onClick={skip}>Skip</button>
            {last && words ? (
              <button type="submit" className="ir-go" aria-label="Submit" title="Submit" disabled={disabled || !ready}>{ARROW}</button>
            ) : (
              <button type="submit" className="btn small ir-ink" disabled={disabled || !ready}>{last ? 'Submit' : 'Next'}</button>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
