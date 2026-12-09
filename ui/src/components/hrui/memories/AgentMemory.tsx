'use client';
// A setup's own memory, as the service chose it for the agent (the memories spec, A1 and C1): on a new setup's save card
// it is a part like the skills, inside the board (start/Assembly MemoryChip), and the card opens Change, which offers
// the four engines and None in a small menu. Drawn from the setup's record, so what is drawn is what was saved. A
// service before 0.40 says nothing of an agent's memory, and then nothing is drawn.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { getAgentMemory, getHarnessMemories, setAgentMemory, type AgentMemoryRead, type MemoryChoice } from '@/lib/memories';
import { announceHarnessMemories } from '../setup/harnessMemories';
import { plain } from '../setup/settingsModel';
import { toast } from '../toast';
import { useDismiss, useProviders } from './parts';
import { VENDORS, vendorName } from './vendors';
import './memories.css';

const SAID = 'hrui:agent-memory';

/** The engine a person reads, and why: the service's own sentence. */
export function lineOf(r: AgentMemoryRead): { engine: string; why: string } {
  return r.memory ? { engine: vendorName(r.memory.engine), why: r.memory.reason || r.reason } : { engine: 'None', why: r.reason };
}

/** Read a setup's memory again and tell every view of it (after something else changed it: a rename it followed). */
export async function announceAgentMemory(hid: string): Promise<void> {
  const r = await getAgentMemory(hid);
  if (r) window.dispatchEvent(new CustomEvent(SAID, { detail: { hid, r } }));
}

/** One setup's memory: undefined while it is read, or where the service doesn't say (`said` false). Every view of the
 *  same setup hears a change made in any of them. */
export function useAgentMemory(hid: string | null | undefined) {
  const [read, setRead] = useState<AgentMemoryRead | undefined>(undefined);
  const [said, setSaid] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const take = useCallback((r: AgentMemoryRead | undefined) => { setRead(r); setSaid(r !== undefined); }, []);
  useEffect(() => {
    if (!hid) { setRead(undefined); setSaid(null); return undefined; }
    let live = true;
    getAgentMemory(hid).then((r) => { if (live) take(r); }).catch(() => { if (live) setSaid(false); });
    const heard = (e: Event) => {
      const d = (e as CustomEvent<{ hid: string; r: AgentMemoryRead }>).detail;
      if (live && d?.hid === hid) take(d.r);
    };
    window.addEventListener(SAID, heard);
    return () => { live = false; window.removeEventListener(SAID, heard); };
  }, [hid, take]);
  /** Give the agent this memory, or none. True once saved; a refusal is said in the service's words. */
  const set = useCallback(async (choice: MemoryChoice, done?: string): Promise<boolean> => {
    if (!hid || busy) return false;
    setBusy(true);
    try {
      const r = await setAgentMemory(hid, choice);
      take(r);
      if (r) window.dispatchEvent(new CustomEvent(SAID, { detail: { hid, r } }));
      // the Agent stack counts what the agent holds: it hears the change too
      getHarnessMemories(hid).then((d) => announceHarnessMemories(hid, d)).catch(() => {});
      if (done) toast(done);
      return true;
    } catch (e) {
      toast(plain(e, 'The memory was not changed. Try again.'));
      return false;
    } finally { setBusy(false); }
  }, [hid, busy, take]);
  return { read, said, busy, set };
}

/** Change: the four engines and None, in a small menu. An engine not running here is shown, and not offered.
 *  `trigger`: what opens it, in place of the Change link (the save card's memory part is itself the button). */
export function EngineMenu({ current, busy, onPick, label = 'Change', trigger, cls }: {
  current: string | null; busy?: boolean; onPick: (choice: MemoryChoice) => void; label?: string;
  trigger?: (t: { open: boolean; toggle: () => void }) => ReactNode; cls?: string;
}) {
  const [open, setOpen] = useState(false);
  // the menu opens under what opened it, from its left edge; where that would run off the right of the window (a part
  // in the card's right-hand column on a phone), from its right edge instead. Opened low in a scrolled conversation, the
  // conversation scrolls just enough to show all of it.
  const [end, setEnd] = useState(false);
  const wrap = useRef<HTMLSpanElement | null>(null);
  const pop = useRef<HTMLDivElement | null>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, wrap, close);
  useLayoutEffect(() => {
    if (!open) { setEnd(false); return; }
    const r = pop.current?.getBoundingClientRect();
    if (r && r.right > window.innerWidth) setEnd(true);
    pop.current?.scrollIntoView?.({ block: 'nearest' });
  }, [open]);
  const { providers } = useProviders();
  const running = (id: string) => !providers || !!providers.find((p) => p.id === id)?.connected;
  const pick = (c: MemoryChoice) => { setOpen(false); onPick(c); };
  return (
    <span className={`mm-popw am-menu${cls ? ` ${cls}` : ''}`} ref={wrap}>
      {trigger ? trigger({ open, toggle: () => setOpen(!open) })
        : <button type="button" className="link-q inl" aria-haspopup="menu" aria-expanded={open} disabled={busy} onClick={() => setOpen(!open)}>{label}</button>}
      {open ? (
        <div className={`mm-pop am-pop${end ? ' end' : ''}`} role="menu" aria-label="Engine" ref={pop}>
          {Object.keys(VENDORS).map((id) => {
            const on = current === id, can = running(id);
            return (
              <button key={id} type="button" role="menuitemradio" aria-checked={on} className={`mm-mi${on ? ' on' : ''}`} disabled={!can || on}
                onClick={() => pick({ engine: id })}>
                <b>{vendorName(id)}</b><small>{can ? VENDORS[id].line : 'Not running here'}</small>
              </button>
            );
          })}
          <div className="mm-pop-sep" />
          <button type="button" role="menuitemradio" aria-checked={current === ''} className={`mm-mi${current === '' ? ' on' : ''}`} disabled={current === ''}
            onClick={() => pick('none')}>
            <b>None</b><small>Every task starts from nothing.</small>
          </button>
        </div>
      ) : null}
    </span>
  );
}
