'use client';
// Start (docs/uxuidesign/console-79, view `start`), put in the order a person reads it (Vivian, 12-03; ported from the
// hosted console, PR #421):
//   1. the question, the one the box answers: "What should your agent do for your users?";
//   2. the box that answers it, drawn as the chat box people know: the sentence on top, and under it one bar with a
//      microphone (start/dictate.ts, in browsers that can) and the round arrow that continues. Empty, it types its
//      examples to itself;
//   3. the three demo tasks, as buttons right under the box: one types its sentence into the box, so you see how to
//      put it; Continue then opens it with the harness and model the design pairs with it, and saving makes a real
//      setup like any other. For a picked demo, the stack it is built on is assembled inside the box, to the right of
//      the sentence (start/Assembled);
//   4. the two ways that start from the person's own code, side by side: the coding-agent setup guide and the
//      migration guide (start/Handoff). Each leads with the API key and the guide it gets.
// The box is the first way ("Start in HarnessRouter"), so that way has no card of its own. Continue (the arrow) opens
// "Set up an agent harness" with what you wrote. This edition has no first-run tour and no demo video, and its
// examples are only the box's own.
import { useEffect, useRef, useState, type CSSProperties, type MouseEvent } from 'react';
import { useBases, useModelCatalog } from '@/lib/harness';
import { DEMOS, baseName, demoOf, demoPick } from './start/demos';
import { Handoff, type HandKind } from './start/Handoff';
import { AssembledPanel, AssembledStrip, lastStep, useAssembly, type Added } from './start/Assembled';
import { loadRecording } from './start/replay';
import { DICTATION_NOTE, useDictation } from './start/dictate';
import { NewSetup, type NewSetupPre } from './NewSetup';

const PLAY = <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M2 1l7 4-7 4z" fill="currentColor" /></svg>;
// the box's own button: the arrow a chat box sends with (its name is still Continue)
const UP = <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
// What the empty box types to itself, one after another, to show how a job is put: the box's own example, then
// two of the setup sheet's (NewSetup's NW_SAMPLES). Example sentences only, never a value read from anywhere.
// Five, one at a time in the box, so the range costs the page no room (Vivian, 12-04: people need to see what they
// could build, voice agents among it, without the page filling up). They are kinds the three demo tasks under the
// box do not show: mail, a phone call, research, a document, a listing.
const SAMPLES = [
  'Answer support emails: look up the order, then draft a reply in our tone.',
  'Voice agent: take a call about a repair, ask what is wrong, then send a quote.',
  'Research a question and cite every statement to its source.',
  'Review a contract and flag the risky clauses.',
  'Write a product listing for each marketplace from one photo.',
];
// the voice button: a microphone, and the square that stops it while it listens
const MIC = <svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><rect x="5.75" y="1.75" width="4.5" height="8" rx="2.25" /><path d="M3.25 7.5a4.75 4.75 0 0 0 9.5 0M8 12.25v2" /></svg>;
const STOP = <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="4.5" y="4.5" width="7" height="7" rx="1.5" fill="currentColor" /></svg>;
const PH = (t: string) => `e.g. ${t}`;
const TYPE_MS = 34, ERASE_MS = 14, HOLD_MS = 2200, GAP_MS = 420;
export function StartPage() {
  const bases = useBases();
  const catalog = useModelCatalog();
  const [ask, setAsk] = useState('');
  const [typingDemo, setTypingDemo] = useState<number | null>(null);
  const [pulse, setPulse] = useState(false);
  const [nw, setNw] = useState<NewSetupPre | null>(null);
  const [hand, setHand] = useState<HandKind | null>(null);
  const ta = useRef<HTMLTextAreaElement | null>(null);
  const go = useRef<HTMLButtonElement | null>(null);
  const box = useRef<HTMLDivElement | null>(null);
  const typeTok = useRef(0);
  useEffect(() => () => { typeTok.current++; }, []);
  // where the cursor goes once a demo has typed its sentence: moved after the render that ends the typing, as
  // Continue is disabled until then and focusing a disabled button does nothing (on a phone the cursor stayed
  // on the demo task's button)
  const focusAfterDemo = useRef<'box' | 'go' | null>(null);
  useEffect(() => {
    const where = focusAfterDemo.current;
    if (typingDemo != null || !where) return;
    focusAfterDemo.current = null;
    if (where === 'go') { go.current?.focus(); return; }
    const el = ta.current;
    if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  }, [typingDemo]);

  // The empty box types its examples as its placeholder, one after another (Vivian, 12-03). Written straight to
  // the element, so the page is not drawn again for every letter; the placeholder in the markup is the first
  // example whole, which is what reduced motion, and a box with the cursor in it, keep. It stops while there is
  // text, while a demo is typing, and while the cursor is in the box.
  const [focused, setFocused] = useState(false);
  // speaking into the box: what is heard is written after what the box already held
  const voice = useDictation((t) => { typeTok.current++; setTypingDemo(null); setPulse(false); setAsk(t); });
  const idle = !ask && typingDemo == null && !focused && !voice.on;
  const sample = useRef(0);
  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    if (!idle || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) { el.placeholder = PH(SAMPLES[sample.current]); return; }
    let timer: ReturnType<typeof setTimeout>;
    let n = 0;
    const type = () => {
      const txt = SAMPLES[sample.current];
      n = Math.min(txt.length, n + 1);
      el.placeholder = PH(txt.slice(0, n));
      timer = setTimeout(n < txt.length ? type : erase, n < txt.length ? TYPE_MS : HOLD_MS);
    };
    const erase = () => {
      n = Math.max(0, n - 2);
      el.placeholder = PH(SAMPLES[sample.current].slice(0, n));
      if (n > 0) { timer = setTimeout(erase, ERASE_MS); return; }
      sample.current = (sample.current + 1) % SAMPLES.length;
      timer = setTimeout(type, GAP_MS);
    };
    // the first example is already there whole: it stays a moment, then the typing begins
    n = SAMPLES[sample.current].length;
    timer = setTimeout(erase, HOLD_MS);
    return () => clearTimeout(timer);
  }, [idle]);

  // the box grows with what is written, up to a point
  useEffect(() => { const el = ta.current; if (el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight + 2, 240) + 'px'; } }, [ask]);

  const startAsk = () => {
    const v = ask.trim();
    if (!v) return;
    voice.stop();
    typeTok.current++;
    const di = demoOf(v);
    setNw(di >= 0 ? { demo: di } : { job: v });
  };

  // a demo writes its sentence into the box, as if someone were typing it; reduced motion gets it at once
  const startDemo = (i: number) => {
    voice.stop();
    const txt = DEMOS[i].instr, tok = ++typeTok.current;
    setTypingDemo(i); setPulse(false);
    const bx = box.current;
    if (bx) { const r = bx.getBoundingClientRect(); if (r.top < 0 || r.bottom > window.innerHeight) bx.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
    const fin = () => {
      focusAfterDemo.current = window.innerWidth > 700 ? 'box' : 'go';
      setTypingDemo(null); setPulse(true);
    };
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) { setAsk(txt); setTimeout(fin, 0); return; }
    const step = Math.max(1, Math.ceil(txt.length / 46));
    let k = 0;
    setAsk('');
    const tick = () => {
      if (typeTok.current !== tok) return;
      k = Math.min(txt.length, k + step);
      setAsk(txt.slice(0, k));
      if (k < txt.length) setTimeout(tick, 16); else fin();
    };
    tick();
  };

  const onDemo = typingDemo ?? demoOf(ask);
  // "Your agent is assembled": a picked demo's stack is put together inside the box, to the right of its sentence
  // (one line in the box's bar where the box is narrow; start/Assembled). Drawn only when the server's list is in
  // and this account can run the demo's own agent harness and model.
  const asm = (() => {
    if (onDemo < 0 || !catalog) return null;
    const p = demoPick(onDemo, bases);
    return p.base && p.model ? { harness: baseName(p.base, bases), model: p.model } : null;
  })();
  // The skills and plugins that demo's setup is saved with, read from its recording's own template (the one
  // "Set up an agent harness" presets it from; a demo's recording is the one recorded for its own index,
  // start/replay.ts): undefined until read, and when there is none or it could not be read, so nothing is said
  // about its parts then.
  const [added, setAdded] = useState<Record<number, Added>>({});
  useEffect(() => {
    if (onDemo < 0 || added[onDemo]) return;
    let live = true;
    const i = onDemo;
    loadRecording(i).then((run) => {
      if (!live) return;
      const t = run?.template;
      setAdded((a) => ({ ...a, [i]: { skill: (t?.skills || []).map((x) => x.name), plugin: (t?.plugins || []).map((x) => x.name) } }));
    }).catch(() => {});
    return () => { live = false; };
  }, [onDemo, added]);
  const asmAdded = onDemo >= 0 ? added[onDemo] : undefined;
  const asmStep = useAssembly(asm ? String(onDemo) : null, lastStep(asmAdded));
  const titleOf = (i: number) => {
    if (!catalog) return undefined;
    const p = demoPick(i, bases);
    if (!p.base) return `${baseName(DEMOS[i].base, bases)} is not available to you`;
    return p.model ? `${baseName(p.base, bases)} · ${p.model}` : baseName(p.base, bases);
  };

  return (
    <div className="scroll">
      <div className="sg sg5 sg-talk">
        <header className="sg-head">
          <h1 className="sg-q"><label htmlFor="stAsk">What should your agent do for your users?</label></h1>
          <p className="sg-lead">Plug a complete agent harness into your app with one API key. No harness engineering.</p>
        </header>
        <div ref={box} className={`st-ask-box sg-ask${asm ? ' has-asm' : ''}`}>
          <textarea ref={ta} id="stAsk" rows={2} placeholder={PH(SAMPLES[0])} value={ask}
            onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
            onChange={(e) => { typeTok.current++; setTypingDemo(null); setAsk(e.target.value); }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); startAsk(); } }} />
          {asm ? <AssembledPanel harness={asm.harness} model={asm.model} step={asmStep} added={asmAdded} about={ask} /> : null}
          <div className="st-ask-bar">
            <span className={`st-ask-n${voice.note ? ' bad' : ''}`} id="stAskN" role="status">{voice.on ? `Listening… ${DICTATION_NOTE}` : voice.note}</span>
            {asm && !voice.on && !voice.note ? <AssembledStrip harness={asm.harness} model={asm.model} step={asmStep} added={asmAdded} /> : null}
            {voice.can ? (
              <button type="button" className={`icon-btn st-mic${voice.on ? ' on' : ''}`} id="stAskMic" aria-pressed={voice.on}
                aria-label={voice.on ? 'Stop listening' : 'Speak'} title={voice.on ? 'Stop listening' : `Speak. ${DICTATION_NOTE}`}
                disabled={typingDemo != null} onClick={() => voice.toggle(ask)}>{voice.on ? STOP : MIC}</button>
            ) : null}
            <button ref={go} type="button" className={`send${pulse ? ' cue' : ''}`} id="stAskGo" aria-label="Continue" title="Continue" disabled={!ask.trim() || typingDemo != null} onClick={startAsk}>{UP}</button>
          </div>
        </div>
        <div className="sg-picks">
          <span className="sg-exl" id="sgPicksL">Or pick an agent to build</span>
          <div className="td-list" role="group" aria-labelledby="sgPicksL">
            {DEMOS.map((d, i) => (
              <button key={i} type="button" className={`td${onDemo === i ? ' on' : ''}`} aria-pressed={onDemo === i} title={titleOf(i)} onClick={() => startDemo(i)}>
                <span className="hx-play" aria-hidden="true">{PLAY}</span><b>{d.short}</b>
              </button>
            ))}
          </div>
        </div>
        <p className="sg-or" id="sgOr">Starting from your coding agent / CLI?</p>
        {/* two plain rows, no drawing: with the box above, the page is three ways to begin and nothing else (Vivian, 12-04) */}
        <div className="sg-tiles" role="group" aria-labelledby="sgOr">
          <button type="button" className="tile sg-way sg-side" style={{ '--wd': 0 } as CSSProperties} onClick={() => setHand('new')}>
            <span className="sg-go" aria-hidden="true">›</span>
            <h2 className="sg-tt">Start in your codebase</h2>
            <p className="sg-d"><span className="sg-d1">Get an API key and the setup guide.</span> <span className="sg-d2">Your coding agent builds the feature and its interface, then connects it to HarnessRouter.</span></p>
          </button>
          <button type="button" className="tile sg-way sg-side" style={{ '--wd': 1 } as CSSProperties} onClick={() => setHand('move')}>
            <span className="sg-go" aria-hidden="true">›</span>
            <h2 className="sg-tt">Migrate without lock-in</h2>
            <p className="sg-d"><span className="sg-d1">Already run an agent? Get an API key and the migration guide.</span> <span className="sg-d2">Your coding agent moves it over and your app stays the same. After that, the agent harness or model switches with one config line.</span></p>
          </button>
        </div>
      </div>
      {nw ? <NewSetup pre={nw} onClose={() => setNw(null)} /> : null}
      {hand ? <Handoff kind={hand} onClose={() => setHand(null)} /> : null}
    </div>
  );
}
