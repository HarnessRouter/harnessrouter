'use client';
// The design's toast: a line at the bottom centre, gone after a few seconds. A longer one (a refusal that says where
// the mistake is) wraps to the screen's width and stays long enough to be read: 2.6 s, plus 40 ms a character past
// the first 40, at most 8 s. Where it would cover the message box or the bar that saves, it stands above them.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';

const EVENT = 'hrui:toast';

export function toast(msg: string): void {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(EVENT, { detail: msg }));
}

export function toastMs(msg: string): number {
  return Math.min(8000, 2600 + 40 * Math.max(0, msg.length - 40));
}

export function ToastHost() {
  const [msg, setMsg] = useState('');
  useEffect(() => {
    let t: ReturnType<typeof setTimeout> | undefined;
    const on = (e: Event) => {
      const m = String((e as CustomEvent).detail || '');
      setMsg(m);
      if (t) clearTimeout(t);
      t = setTimeout(() => setMsg(''), toastMs(m));
    };
    window.addEventListener(EVENT, on);
    return () => { window.removeEventListener(EVENT, on); if (t) clearTimeout(t); };
  }, []);
  const box = useRef<HTMLDivElement | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const bars = [...document.querySelectorAll('.uac-composer, .composer, .savebar')];
    const place = () => {
      el.style.bottom = '';
      if (el.hidden) return;
      const at = el.getBoundingClientRect();
      const tops = bars.map((x) => x.getBoundingClientRect())
        .filter((b) => b.height > 0 && at.top < b.bottom + 8 && at.bottom > b.top - 8 && at.left < b.right && at.right > b.left)
        .map((b) => b.top);
      if (tops.length) el.style.bottom = `${window.innerHeight - Math.min(...tops) + 8}px`;
    };
    place();
    if (el.hidden || typeof ResizeObserver === 'undefined') return;
    const grows = new ResizeObserver(place);      // a message box grows as it is written in
    bars.forEach((x) => grows.observe(x));
    return () => grows.disconnect();
  }, [msg]);
  return <div ref={box} className="toast" role="status" hidden={!msg}>{msg}</div>;
}
