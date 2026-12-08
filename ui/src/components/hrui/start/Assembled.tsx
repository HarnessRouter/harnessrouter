'use client';
// "Your agent is assembled" on Start (Vivian, 12-03): when a demo task is picked, the stack that task is built on
// is put together one brick at a time, while its sentence types in. What is built is the person's agent, and the
// line over it says so (Vivian, 12-04: once the bricks are up, people must know the thing is an agent; it read
// "Assembled for this job" before): "Assembling your agent" while it is built, "Your agent is assembled" once whole. It sits inside the box, to the right of the
// sentence (AssembledPanel): the console's own tower (tower.ts, the one on every card in Harness Studio), small,
// and beside it the short names of what it is built from. The sentence on the left is the instructions, so they
// are not said again on the right. Where the box is too narrow for two columns, the same thing is one line in the
// box's bar (AssembledStrip). Neither takes room of its own on the page, and both sit inside what the first-run
// tour lights up. (The first version drew a large card under the box: it took too much of the page.)
//
// Every brick is real: the agent harness and the model are the demo's own pair as this account can run them
// (demos.ts demoPick, which Start passes in already checked), and HarnessRouter's layer is the same on every agent
// harness. Its skills and plugins are the ones the demo's setup is saved with (recorded.ts DEMO_TEMPLATES, read by
// Start through replay.ts loadRecording): each stands on the tower and is named under it, and until they are read
// none is drawn. The kinds of part it does not have are named as what can be added. Nothing is saved by this
// drawing; the arrow in the box continues to "Set up an agent harness", as before. A sentence of the
// person's own gets no drawing: the agent harness and model for it are picked in the setup sheet, and are not
// known here.
import { useEffect, useMemo, useState } from 'react';
import { Iso } from '../Iso';
import { Fig3D, figKind } from './Fig3D';
import { PARTS, SUBS, isoSvg, type Drops, type States, type Tower } from '../tower';

const SUB_KEYS = SUBS.map((x) => x[0]);
/** The skills and plugins a demo's setup is saved with, by name. */
export interface Added { skill: string[]; plugin: string[] }
const NONE: Added = { skill: [], plugin: [] };
/** The steps, in the order the bricks are built: what is built at each, and what is next after it. After
 *  HarnessRouter's layer comes one more step when the setup has parts of its own: they land on top. */
const STEPS: { built: string[]; next: string[] }[] = [
  { built: [], next: ['b-runtime'] },
  { built: ['b-runtime'], next: ['model'] },
  { built: ['model'], next: ['task'] },
  { built: ['task'], next: ['backend', ...SUB_KEYS] },
  { built: ['backend', ...SUB_KEYS], next: [] },
];
/** How long each step stands before the next, in ms: the fifth is the layer of seven, which lands brick by brick. */
const STEP_MS = [450, 620, 620, 620, 900];
/** The step at which HarnessRouter's layer is built, and the one at which the setup's own parts land. */
export const LAYER_STEP = STEPS.length - 1, PARTS_STEP = STEPS.length;
/** The last step of a setup with these parts. */
export const lastStep = (added?: Added | null): number => (added && added.skill.length + added.plugin.length ? PARTS_STEP : LAYER_STEP);

/** The tower after `step` steps, and the bricks that land at that step. The app is never connected by it, and
 *  the only parts on it are the setup's own (`added`), from PARTS_STEP. */
export function assembledAt(harness: string, model: string, step: number, added?: Added | null): { tower: Tower; drops: Drops } {
  const st: States = {}, drops: Drops = {}, a = added || NONE, withParts = step >= PARTS_STEP;
  for (let i = 0; i <= Math.min(step, LAYER_STEP); i++) {
    STEPS[i].built.forEach((k) => { st[k] = 'built'; });
    STEPS[i].next.forEach((k) => { st[k] = 'next'; });
  }
  const parts = { skill: withParts ? a.skill.length : 0, plugin: withParts ? a.plugin.length : 0, mcp: 0, env: 0, memory: 0 };
  if (parts.skill) st.skill = 'built';
  if (parts.plugin) st.plugin = 'built';
  if (step <= LAYER_STEP) STEPS[step].built.forEach((k, n) => { if (k !== 'backend') drops[k] = step === LAYER_STEP ? n * 70 : 0; });
  else { if (parts.skill) drops['part:skill'] = 0; if (parts.plugin) drops['part:plugin'] = parts.skill ? 140 : 0; }
  return { tower: { harness, model, parts, st }, drops };
}

/** How far the stack of `what` is built, from nothing to whole: it starts again whenever `what` changes (another
 *  demo), and is whole at once under reduced motion. `what` null: nothing is being assembled. */
export function useAssembly(what: string | null, last: number = LAYER_STEP): number {
  const [at, setAt] = useState<{ what: string | null; step: number }>({ what, step: 0 });
  const step = at.what === what ? at.step : 0;
  useEffect(() => {
    if (what == null) return;
    if (at.what !== what) { setAt({ what, step: 0 }); return; }
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) { if (at.step < last) setAt({ what, step: last }); return; }
    if (at.step >= last) return;
    const t = setTimeout(() => setAt((a) => (a.what === what ? { what, step: a.step + 1 } : a)), STEP_MS[at.step]);
    return () => clearTimeout(t);
  }, [what, at, last]);
  return step;
}

/** What the drawing is called: the person's agent, being assembled and then assembled. */
export const assembledTitle = (step: number, added?: Added | null): string => (step >= lastStep(added) ? 'Your agent is assembled' : 'Assembling your agent');

/** The same parts as items of the panel's one list. */
function AddedItems({ added, on }: { added: Added; on: boolean }) {
  return (
    <>
      {added.skill.map((n) => <li key={'s' + n} className={`sg-asm-c f-skill${on ? ' on' : ''}`}>Skill · {n}</li>)}
      {added.plugin.map((n) => <li key={'p' + n} className={`sg-asm-c f-plugin${on ? ' on' : ''}`}>Plugin · {n}</li>)}
    </>
  );
}

/** The setup's own parts as chips, each in its part's colour and under its part's name. */
function AddedChips({ added, on }: { added: Added; on: boolean }) {
  return (
    <>
      {added.skill.map((n) => <span key={'s' + n} className={`sg-asm-c f-skill${on ? ' on' : ''}`}>Skill · {n}</span>)}
      {added.plugin.map((n) => <span key={'p' + n} className={`sg-asm-c f-plugin${on ? ' on' : ''}`}>Plugin · {n}</span>)}
    </>
  );
}

/** Inside the box, to the right of the sentence: the agent this sentence makes, put together before the eyes (its
 *  figure, start/Fig3D: the creature its job gives it, on HarnessRouter's base; the tower where WebGL is not to be
 *  had), then what the person chooses for it by name: its agent harness, its model, and its own skills and plugins.
 *  Nothing else is listed: HarnessRouter is the base it stands on, and what could be added later is not this
 *  moment's business (Vivian, 12-04: less is more). `added` undefined: its parts are not read yet, so nothing is
 *  said about them. `about`: the sentence, which with nothing else to go on says what kind of creature it is. */
export function AssembledPanel({ harness, model, step, added, about = '' }: { harness: string; model: string; step: number; added?: Added | null; about?: string }) {
  const [flat, setFlat] = useState(false);
  const svg = useMemo(() => {
    const a = assembledAt(harness, model, step, added);
    return isoSvg(a.tower, 9, false, false, step > 0 ? a.drops : null);
  }, [harness, model, step, added]);
  // the figure is the whole agent, building itself once: its parts are known as soon as they are read
  const whole = useMemo(() => assembledAt(harness, model, lastStep(added), added).tower, [harness, model, added]);
  const kind = figKind(about);
  const on = (n: number) => (step >= n ? ' on' : '');
  const names = [harness, model, ...(added ? [...added.skill, ...added.plugin] : [])].join(', ');
  const title = assembledTitle(step, added);
  return (
    <aside className="sg-asm-p" aria-label={`${title}: ${names}`}>
      <p className="sg-asm-sl">{title}</p>
      <div className="sg-asm-pb">
        {flat ? <Iso svg={svg} className="sg-asm-pt" />
          : <div className="sg-asm-fig"><Fig3D key={`${kind}|${harness}|${model}|${added ? names : ''}`} tower={whole} kind={kind} label={title} onFail={() => setFlat(true)} /></div>}
        <ul>
          <li className={`sg-asm-c${on(1)}`}>{harness}</li>
          <li className={`sg-asm-c${on(2)}`}>{model}</li>
          {added ? <AddedItems added={added} on={step >= PARTS_STEP} /> : null}
        </ul>
      </div>
    </aside>
  );
}

/** The same in one line, in the box's bar, where the box is too narrow for the panel: a small tower and the
 *  names of its bricks. */
export function AssembledStrip({ harness, model, step, added }: { harness: string; model: string; step: number; added?: Added | null }) {
  const svg = useMemo(() => isoSvg(assembledAt(harness, model, step, added).tower, 6, false), [harness, model, step, added]);
  const on = (n: number) => (step >= n ? ' on' : '');
  return (
    <span className="sg-asm-s" aria-hidden="true">
      <Iso svg={svg} className="mini-iso" />
      <span className={`sg-asm-c${on(1)}`}>{harness}</span>
      <span className={`sg-asm-c mdl${on(2)}`}>{model}</span>
      <span className={`sg-asm-c more${on(LAYER_STEP)}`}>HarnessRouter</span>
      {added ? <span className="sg-asm-sa more"><AddedChips added={added} on={step >= PARTS_STEP} /></span> : null}
    </span>
  );
}
