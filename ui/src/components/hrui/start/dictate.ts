'use client';
// Speaking into Start's box (Vivian, 12-03: a voice button in the box's bar, as chat products have). The
// browser's own speech recognition writes what it hears; where a browser has none, `can` is false and the
// button is not drawn, so there is never a microphone that does nothing. Nothing is recorded or kept here:
// the words go into the box, where the person reads and edits them before continuing.
import { useCallback, useEffect, useRef, useState } from 'react';

interface Heard { readonly isFinal: boolean; readonly 0: { readonly transcript: string } }
interface HearEvent { readonly resultIndex: number; readonly results: ArrayLike<Heard> }
interface Hearer {
  lang: string; continuous: boolean; interimResults: boolean;
  onresult: ((e: HearEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
type HearerCtor = new () => Hearer;

function hearer(): HearerCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { SpeechRecognition?: HearerCtor; webkitSpeechRecognition?: HearerCtor };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

/** What to say when listening stopped by itself, by the browser's own reason; '' for a plain stop. */
export function whyStopped(error: string): string {
  if (error === 'not-allowed' || error === 'service-not-allowed') return 'The microphone is turned off for this site. Allow it in your browser to speak.';
  if (error === 'audio-capture') return 'No microphone was found.';
  if (error === 'network') return 'Speech could not be turned into text just now. Try again.';
  if (error === 'aborted' || error === 'no-speech' || !error) return '';
  return 'That could not be heard. Try again.';
}

/** `before` and what was heard after it, as one sentence in the box. */
export function joined(before: string, heard: string): string {
  const h = heard.trim();
  if (!h) return before;
  return before && !/\s$/.test(before) ? `${before} ${h}` : before + h;
}

export interface Dictation {
  /** this browser can turn speech into text */
  can: boolean;
  /** listening now */
  on: boolean;
  /** why it stopped by itself, when it did */
  note: string;
  /** start listening after `before` (what the box holds), or stop */
  toggle: (before: string) => void;
  stop: () => void;
}

/** Said where a person speaks (CAT 12-06, privacy): the browser turns the voice into text, and Chrome, Edge and Safari do it
 *  through their maker's speech service, not on this computer. Shown on the mic and while it listens. */
export const DICTATION_NOTE = 'Your browser turns your voice into text; in Chrome that goes through Google\'s speech service.';

export function useDictation(onText: (text: string) => void): Dictation {
  const [can, setCan] = useState(false);
  const [on, setOn] = useState(false);
  const [note, setNote] = useState('');
  const rec = useRef<Hearer | null>(null);
  const write = useRef(onText);
  write.current = onText;
  // after the first draw, so the server's page and the browser's first draw agree
  useEffect(() => { setCan(!!hearer()); }, []);
  const stop = useCallback(() => { rec.current?.stop(); }, []);
  useEffect(() => () => { const r = rec.current; rec.current = null; if (r) { r.onresult = r.onerror = r.onend = null; r.abort(); } }, []);

  const toggle = useCallback((before: string) => {
    if (rec.current) { rec.current.stop(); return; }
    const Ctor = hearer();
    if (!Ctor) return;
    const r = new Ctor();
    r.lang = navigator.language || 'en-US';
    r.continuous = true;
    r.interimResults = true;
    let done = '';   // what has been heard for good; the words still being worked out follow it
    r.onresult = (e) => {
      let live = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const t = e.results[i][0].transcript;
        if (e.results[i].isFinal) done += t; else live += t;
      }
      write.current(joined(before, done + live));
    };
    r.onerror = (e) => { setNote(whyStopped(e.error)); };
    r.onend = () => { if (rec.current === r) rec.current = null; setOn(false); };
    rec.current = r;
    setNote('');
    try { r.start(); setOn(true); }
    catch { rec.current = null; setOn(false); setNote(whyStopped('unknown')); }
  }, []);

  return { can, on, note, toggle, stop };
}
