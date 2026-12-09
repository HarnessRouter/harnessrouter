'use client';
// The save card (docs/uxuidesign/console-91: backendShow in its bs-save form, bsTop, buildSeq): the
// setup New setup composed, put together brick by brick, at the top of its first task's
// conversation. A brick lands when the call that saves it has answered, never on a timer of its own:
// the agent harness, the model and the instructions with the harness itself; the skills with it too
// (they are saved in the same record); each plugin when its attach answers. HarnessRouter's included
// parts are the platform's own features, the same for every harness, so they are on as soon as the
// harness exists; they land one after another only so the eye can follow (a few tenths of a second,
// after the save that made them true). Reopened later, the card is drawn from the setup's record
// (assemblyOfRow), settled: nothing lands again.
import { useEffect, useState, type ReactNode } from 'react';
import { listPlugs } from '@/lib/plugs';
import { partIcon } from '../bricks';
import { SUBS } from '../tower';
import type { SetupRow } from '../setups';
import { pluginName } from '../setup/setupParts';
import { slabIcon } from './art';
import type { Composed, Part } from './compose';
import { Markup } from '../Markup';
import { EngineMenu, lineOf, useAgentMemory } from '../memories/AgentMemory';
import type { AgentMemoryRead, MemoryChoice } from '@/lib/memories';

const CHECK_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" aria-hidden="true"><path d="M5 12l5 5L20 7"/></svg>';
const CHEV = <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.4} aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>;
const STAGGER_MS = 70;

/** Where one attach stands: being saved, saved, or refused. */
export type Attach = 'now' | 'on' | 'off';

export interface AssemblyState {
  cfg: Composed;
  /** the harness record has been created (the time it answered, for the stagger) */
  savedAt: number | null;
  /** each plugin's attach, by the composer's id */
  plugins: Record<string, Attach>;
  /** everything has answered */
  done: boolean;
  /** what a person added that is on, from the setup's record once it is read (withRecord,
   *  assemblyOfRow): the skills and tools the card names, never a built-in, and its plugins once the
   *  record names them all and nothing is still being attached */
  added?: { skills: Part[]; tools: Part[]; plugins?: Part[] };
  /** the setup, once saved: its memory line reads the setup's own record, and Change changes it */
  hid?: string;
}

const onParts = (l: { key: string; name: string; on: boolean }[]) => l.filter((x) => x.on).map((x) => ({ id: x.key, name: x.name }));
/** The plugins a setup's record includes that are on, by name (`labels`: a workspace plugin's name by its type). */
const recordPlugins = (r: SetupRow, labels: Record<string, string>): Part[] =>
  r.added.plugins.filter((p) => p.on).map((p) => ({ id: p.kind === 'plug' ? p.type : p.key, name: pluginName(p, labels) }));
const count = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;

/** The skills a card names as added before the setup's record is read: a template's own skills,
 *  saved with the setup. The composer's skill picks are the agent harness's built-ins, which no one
 *  added, so none. (The Agent stack counts the same while the save lands, buildStack.) */
export const addedSkillsOf = (cfg: Composed): Part[] => (cfg.ownSkills?.length ? cfg.skills : []);

/** What the card names besides its plugins: what a person added that is on (setupParts.ts, scope
 *  'added'), the same as the Agent stack beside it; never a built-in skill or tool. */
export function cardParts(s: AssemblyState): { skills: Part[]; tools: Part[] } {
  const a = s.added || { skills: addedSkillsOf(s.cfg), tools: [] };
  return { skills: a.skills, tools: a.tools };
}

/** The plugins the card names in one tile, as it names the skills and tools: once the record names
 *  them all, every plugin it includes, whatever added it (a plugin package as well as a workspace
 *  plugin), less the ones the card says are not connected yet. null while the card draws each
 *  plugin's attach as it lands (cfg.plugins). */
export function cardPlugins(s: AssemblyState): Part[] | null {
  const all = s.added?.plugins;
  if (!all) return null;
  const needed = new Set(s.cfg.connectionsNeeded.flatMap((p) => [p.id, p.name]));
  return all.filter((p) => !needed.has(p.id) && !needed.has(p.name));
}

/** The card once the setup is saved: drawn from what was saved, read again whenever the setup's
 *  record is: its name, model and instructions as they stand now (a rename in Settings shows here),
 *  its skills and tools the ones its record says a person added, and, once every attach has answered,
 *  only the plugins it still includes. Its plugins land as each attach answers. */
export function withRecord(s: AssemblyState, r: SetupRow | null | undefined): AssemblyState {
  if (!r || s.savedAt == null) return s;
  const h = r.h;
  const cfg: Composed = {
    ...s.cfg,
    name: h.name || s.cfg.name,
    instructions: h.systemPrompt || s.cfg.instructions,
    model: h.defaultModel || s.cfg.model,
    baseName: r.baseName || s.cfg.baseName,
  };
  // the plugins it includes now, where the record names them all (a binding not read names none)
  const names = s.done && !r.added.plugins.some((p) => p.kind === 'unread') && r.binding !== undefined
    ? new Set(r.added.plugins.filter((p) => p.on).map((p) => (p.kind === 'plug' ? p.type : p.kind === 'package' ? p.name : '')))
    : null;
  if (names) {
    cfg.plugins = s.cfg.plugins.filter((p) => names.has(p.id) || names.has(p.name));
    cfg.connectionsNeeded = s.cfg.connectionsNeeded.filter((p) => names.has(p.id) || names.has(p.name));
  }
  // its plugins as the record names them, a workspace plugin by the name the build gave it
  const labels = Object.fromEntries([...s.cfg.plugins, ...s.cfg.connectionsNeeded].map((p) => [p.id, p.name]));
  const plugins = names ? recordPlugins(r, labels) : undefined;
  return { ...s, cfg, hid: h.id, added: { skills: onParts(r.added.skills), tools: onParts(r.added.tools), ...(plugins ? { plugins } : {}) } };
}

/** The card a saved setup's record draws, settled: its agent harness, model and instructions, the
 *  parts HarnessRouter runs, and what a person added that is on (its skills, tools and plugins,
 *  setup/setupParts.ts scope 'added', plugins by their names where they are known: `labels`, the
 *  workspace plugins' names by type). */
export function assemblyOfRow(r: SetupRow, labels: Record<string, string> = {}): AssemblyState {
  const h = r.h;
  const plugins = recordPlugins(r, labels);
  const added = { skills: onParts(r.added.skills), tools: onParts(r.added.tools), plugins };
  const cfg: Composed = {
    name: h.name, instructions: h.systemPrompt || '', exampleTask: '', base: h.base, baseName: r.baseName, model: h.defaultModel || '',
    skills: added.skills, plugins, connectionsNeeded: [],
  };
  return { cfg, savedAt: h.createdAt || 0, plugins: Object.fromEntries(plugins.map((p) => [p.id, 'on' as Attach])), done: true, added, hid: h.id };
}

type Look = 'on' | 'now' | 'wait' | 'lock';

function Chip({ fam, lab, name, tip, look, delay, note, still, cls, press }: {
  fam: string; lab?: string; name: string; tip: string; look: Look; delay?: number; note?: string; still?: boolean; cls?: string;
  /** the whole tile is the button that opens a menu (the memory's Change), with the menu's arrow */
  press?: { onClick: () => void; open: boolean; label: string; disabled?: boolean };
}) {
  const on = look === 'on', pop = on && !still;
  const html = partIcon(on ? 'built' : 'empty', fam) + (on ? '<span class="bs-ok">' + CHECK_SVG + '</span>' : '');
  const className = `bs-t ${look}${pop ? ' pop' : ''}${cls ? ` ${cls}` : ''}`;
  const style = pop && delay ? { animationDelay: `${delay}ms` } : undefined;
  const body = (
    <>
      <Markup className="bs-c" html={html} />
      <span className="bs-x">{note || lab ? <small>{note || lab}</small> : null}<b>{name}</b></span>
      {press ? <span className="bs-go">{CHEV}</span> : null}
    </>
  );
  if (press) {
    return (
      <button type="button" className={className} style={style} title={tip} aria-haspopup="menu" aria-expanded={press.open}
        aria-label={press.label} disabled={press.disabled} onClick={press.onClick}>{body}</button>
    );
  }
  return <div className={className} style={style} title={tip}>{body}</div>;
}

/** The agent's memory, a part like its skills: memory's own yellow brick, "Memory" over the engine's name, inside the
 *  board. The service's reason is the tile's tooltip, never a sentence on the card. Saved (`hid`), the tile opens
 *  Change: the four engines and None. Before the harness exists it is what the build proposes, with nothing to change
 *  yet. A service before 0.40 says nothing of an agent's memory, and then there is no tile. */
function MemoryChip({ hid, proposed, still, delay }: { hid?: string; proposed?: AgentMemoryRead | null; still: boolean; delay: number }) {
  const { read, busy, set } = useAgentMemory(hid);
  const r = hid ? read : proposed || undefined;
  if (!r) return null;
  const { engine, why } = lineOf(r);
  const look: Look = r.memory ? 'on' : 'wait';
  const tip = why ? `Memory: ${engine}. ${why}` : `Memory: ${engine}`;
  if (!hid) return <Chip still={still} fam="memory" lab="Memory" name={engine} tip={tip} look={look} delay={delay} cls="am-card" />;
  const pick = (c: MemoryChoice) => void set(c, c === 'none' ? 'Memory off. Each task starts from nothing.' : 'Memory changed.');
  return (
    <EngineMenu current={r.memory ? r.memory.engine : ''} busy={busy} onPick={pick} cls="am-cardw"
      trigger={({ open, toggle }) => (
        <Chip still={still} fam="memory" lab="Memory" name={engine} tip={tip} look={look} delay={delay} cls="am-card"
          press={{ onClick: toggle, open, label: `Memory: ${engine}. Change`, disabled: busy }} />
      )} />
  );
}

/** The instructions as the brick names them (the design's cutWords): their opening words, cut at a
 *  word, the whole of them in the brick's tooltip. */
function cutWords(s: string, n = 44): string {
  const t = s.replace(/\s+/g, ' ').trim();
  if (t.length <= n) return t;
  const cut = t.slice(0, n), at = cut.lastIndexOf(' ');
  return `${(at > n / 2 ? cut.slice(0, at) : cut).replace(/[\s.,;:]+$/, '')}…`;
}

/** A card saved this long ago is drawn settled: its bricks are in place, none lands again. */
const SETTLED_MS = 4000;

export function Assembly({ s }: { s: AssemblyState }) {
  const { cfg } = s;
  const saved = s.savedAt != null;
  const still = s.done && saved && Date.now() - (s.savedAt as number) > SETTLED_MS;
  const g1: ReactNode[] = [
    <Chip still={still} key="h" fam="harness" lab="Agent harness" name={cfg.baseName} tip={`Agent harness: ${cfg.baseName}`} look={saved ? 'on' : 'now'} />,
    <Chip still={still} key="m" fam="model" lab="Model" name={cfg.model} tip={`Model: ${cfg.model}`} look={saved ? 'on' : 'now'} delay={saved ? STAGGER_MS : 0} />,
    <Chip still={still} key="i" fam="task" lab="Instructions" name={cutWords(cfg.instructions)} tip={`Instructions: ${cfg.instructions}`} look={saved ? 'on' : 'now'} delay={saved ? 2 * STAGGER_MS : 0} />,
  ];
  const included = SUBS.map(([k, , label], i) => (
    <Chip still={still} key={k} fam="backend" name={label} tip={`${label}, run by HarnessRouter`} look={saved ? 'on' : 'wait'} delay={(3 + i) * STAGGER_MS} />
  ));
  const late = (3 + SUBS.length) * STAGGER_MS;
  const g3: ReactNode[] = [];
  const { skills, tools } = cardParts(s);
  const plugins = cardPlugins(s);
  if (skills.length) {
    const names = skills.map((x) => x.name).join(', ');
    g3.push(<Chip still={still} key="skill" fam="skill" lab={count(skills.length, 'skill')} name={names} tip={`Skills: ${names}`} look={saved ? 'on' : 'wait'} delay={late} />);
  }
  if (tools.length) {
    const names = tools.map((x) => x.name).join(', ');
    g3.push(<Chip still={still} key="tool" fam="mcp" lab={count(tools.length, 'tool')} name={names} tip={`Tools: ${names}`} look={saved ? 'on' : 'wait'} delay={late} />);
  }
  if (plugins?.length) {
    const names = plugins.map((x) => x.name).join(', ');
    g3.push(<Chip still={still} key="plugin" fam="plugin" lab={count(plugins.length, 'plugin')} name={names} tip={`Plugins: ${names}`} look="on" delay={late} />);
  }
  // while it is saved, each plugin as its attach answers; once the record names them all, the tile above
  if (!plugins) cfg.plugins.forEach((p, i) => {
    const st = s.plugins[p.id];
    const look: Look = st === 'on' ? 'on' : st === 'now' ? 'now' : st === 'off' ? 'lock' : 'wait';
    g3.push(<Chip still={still} key={`p-${p.id}`} fam="plugin" lab="Plugin" name={p.name} tip={`Plugin: ${p.name}`} look={look}
      note={st === 'off' ? 'Not added' : undefined} delay={st === 'on' ? (i + 1) * STAGGER_MS : 0} />);
  });
  // the agent's memory: the setup's own once it is saved (Change is offered then), else what the build proposes
  if (s.hid && s.done) g3.push(<MemoryChip key="memory" hid={s.hid} still={still} delay={late} />);
  else if (cfg.memory) g3.push(<MemoryChip key="memory" proposed={cfg.memory} still={still} delay={late} />);
  cfg.connectionsNeeded.forEach((p) => {
    g3.push(<Chip still={still} key={`n-${p.id}`} fam="plugin" name={p.name} tip={`${p.name} is not connected yet`} look={s.done ? 'lock' : 'wait'}
      note={s.done ? 'Not connected' : 'Plugin'} />);
  });
  return (
    <div className="bs-wrap"><section className={`bs bs-compact bs-save ${s.done ? 'done' : 'building'}`} aria-label="Your harness">
      <div className="bs-h">
        <span className="bs-ic" aria-hidden="true">
          <Markup style={{ display: 'block' }} html={slabIcon()} />
          {s.done ? <Markup className="bs-done" html={CHECK_SVG} /> : null}
        </span>
        <span className="bs-tt" role="status"><span className="bs-k">{cfg.name}</span><b>{s.done ? 'Harness saved.' : 'Saving your harness…'}</b></span>
      </div>
      <div className="bs-board">
        <div className="bs-grid bs-g1">{g1}</div>
        <span className="bs-gl">HarnessRouter · included</span>
        <div className="bs-grid">{included}</div>
        {g3.length ? <div className="bs-grid bs-g3">{g3}</div> : null}
      </div>
    </section></div>
  );
}

/** The card of a setup's first task reopened later: drawn from the setup's record, settled. The
 *  workspace plugins it includes are named from the plugin catalog once it is read. */
export function RecordCard({ r }: { r: SetupRow }) {
  const wants = r.added.plugins.some((p) => p.kind === 'plug');
  const [labels, setLabels] = useState<Record<string, string> | null>(wants ? null : {});
  useEffect(() => {
    if (!wants) { setLabels({}); return; }
    let alive = true;
    listPlugs().then((c) => { if (alive) setLabels(Object.fromEntries(c.plugs.map((p) => [p.type, p.label]))); })
      .catch(() => { if (alive) setLabels({}); });
    return () => { alive = false; };
  }, [wants]);
  if (labels === null) return null;
  return <Assembly s={assemblyOfRow(r, labels)} />;
}
