/** @jest-environment jsdom */
// The call sheet, drawn with stand-ins for the microphone, the audio, the service and the socket: the title row
// holds the title and the close alone; the state line follows the call; the transcript shows what was said; Mute
// and Hang up while it is on, Close and Call again once it is over; and the sheet closing ends the call, the
// microphone with it. No native dialog anywhere.
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/harness', () => ({ gwHeaders: () => ({}), basesDoc: jest.fn() }));

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { CallSheet } from './CallSheet';
import type { CallAudio } from './callAudio';
import type { CallDeps, Placed } from './voiceCall';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState = 0; binaryType = ''; bufferedAmount = 0; closedWith: number | null = null; sent: unknown[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(d: unknown) { this.sent.push(d); }
  close(code?: number) { this.closedWith = code ?? 1005; this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  text(e: unknown) { this.onmessage?.({ data: JSON.stringify(e) }); }
}

let root: Root; let el: HTMLElement;
const stopped: boolean[] = [];
const ended: string[] = [];
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
const q = (id: string) => document.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const words = (id: string) => q(id)?.textContent || '';

function deps(over: Partial<{ mic: () => Promise<MediaStream>; placed: Placed }> = {}): CallDeps {
  return {
    getUserMedia: jest.fn(() => {
      if (over.mic) return over.mic();
      const i = stopped.push(false) - 1;
      const t = { enabled: true, stop: () => { stopped[i] = true; } };
      return Promise.resolve({ getTracks: () => [t], getAudioTracks: () => [t] } as unknown as MediaStream);
    }) as unknown as CallDeps['getUserMedia'],
    startAudio: async (stream) => ({
      play: () => {}, clear: () => {}, setMuted: () => {},
      close: () => { for (const t of stream.getTracks()) t.stop(); },
    }) as CallAudio,
    placeCall: async () => over.placed || { ok: true, sid: 'hrrt_1', connectUrl: 'wss://voice.example/v1/realtime/connect', token: 't', maxMinutes: 10 },
    endCall: (sid) => { ended.push(sid); },
    socket: (url) => new FakeSocket(url) as unknown as WebSocket,
  };
}

async function show(d: CallDeps, onClose = jest.fn()) {
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<CallSheet harnessId="chrn_a" name="Neo" onClose={onClose} deps={d} />); });
  await flush();
  return onClose;
}

beforeEach(() => {
  FakeSocket.all = []; stopped.length = 0; ended.length = 0;
  for (const k of ['alert', 'confirm', 'prompt'] as const) window[k] = jest.fn(() => { throw new Error(`native ${k}`); }) as never;
});
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

test('the title row holds the title and the close alone', async () => {
  await show(deps());
  const top = document.querySelector('.sheet-top')!;
  expect(top.querySelector('h3')!.textContent).toBe('Call Neo');
  expect(Array.from(top.querySelectorAll('button')).map((b) => b.getAttribute('aria-label'))).toEqual(['Close']);
  expect(top.querySelectorAll('input, select, textarea, [role="tab"]')).toHaveLength(0);
  expect(document.querySelector('[role="dialog"]')!.getAttribute('aria-labelledby')).toBe('callh');
});

test('placed and connecting, then live with what is said, then hung up: ended in words, with Close', async () => {
  await show(deps());
  expect(words('call-state')).toBe('Connecting…');
  expect(document.querySelector('.sheet-top .sub')!.textContent).toContain('Calls last up to 10 minutes.');
  expect(q('call-mute')!.hasAttribute('disabled')).toBe(true);
  const ws = FakeSocket.all[0];
  await act(async () => {
    ws.open();
    ws.text({ type: 'realtime.session.live' });
    ws.text({ type: 'response.created', response: { id: 'r1', input: [] } });
    ws.text({ type: 'realtime.output_transcript.delta', response_id: 'r1', item_id: 'm1', delta: 'Two meetings today.' });
    ws.text({ type: 'realtime.input_transcript.done', item_id: 'u1', transcript: 'What is on today?' });
    ws.text({ type: 'response.output_item.added', response_id: 'r1', item: { type: 'function_call', call_id: 'c1', name: 'calendar__list_events' } });
  });
  expect(words('call-state')).toMatch(/^Live · 0:0\d$/);
  const lines = Array.from(q('call-transcript')!.querySelectorAll('li')).map((l) => l.textContent);
  expect(lines).toEqual(['YouWhat is on today?', 'NeoTwo meetings today.', 'Using list events · calendar']);
  expect(q('call-mute')!.hasAttribute('disabled')).toBe(false);
  await act(async () => { q('call-mute')!.click(); });
  expect(q('call-mute')!.textContent).toBe('Unmute');
  expect(words('call-state')).toContain('Muted');
  await act(async () => { q('call-hangup')!.click(); });
  expect(words('call-state')).toMatch(/^Call ended · 0:0\d$/);
  expect(words('call-why')).toBe('You hung up.');
  expect(ws.closedWith).toBe(1000);
  expect(ended).toEqual(['hrrt_1']);
  expect(stopped).toEqual([true]);
  expect(q('call-hangup')).toBeNull();
  expect(q('call-again')).toBeNull();               // a call you ended is not offered again
  expect(q('call-close')!.textContent).toBe('Close');
  // the tool that never answered reads as used, not still running
  expect(q('call-transcript')!.textContent).toContain('Used list events');
});

test('a refused microphone is said in the sheet, with Call again, and no call is placed', async () => {
  const mic = jest.fn(() => Promise.reject(Object.assign(new Error('x'), { name: 'NotAllowedError' })));
  const d = deps({ mic });
  await show(d);
  expect(words('call-state')).toBe('Call failed');
  expect(words('call-error')).toMatch(/^Microphone access is blocked\./);
  expect(q('call-error')!.getAttribute('role')).toBe('alert');
  expect(q('call-transcript')).toBeNull();
  expect(FakeSocket.all).toHaveLength(0);
  await act(async () => { q('call-again')!.click(); });
  await flush();
  expect(mic).toHaveBeenCalledTimes(2);
});

test('calls turned off are said in words, with Close alone', async () => {
  await show(deps({ placed: { ok: false, error: 'Calls are turned off on this instance.', retry: false } }));
  expect(words('call-error')).toBe('Calls are turned off on this instance.');
  expect(q('call-again')).toBeNull();
  expect(stopped).toEqual([true]);
});

test('a click on the dimmed page or Escape does not hang up a call that is on; the close does, and the microphone goes', async () => {
  const onClose = await show(deps());
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].text({ type: 'realtime.session.live' }); });
  const scrim = document.querySelector<HTMLElement>('.scrim')!;
  await act(async () => { scrim.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); });
  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); });
  expect(onClose).not.toHaveBeenCalled();
  await act(async () => { document.querySelector<HTMLElement>('.sheet-top [aria-label="Close"]')!.click(); });
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(stopped).toEqual([true]);
  expect(ended).toEqual(['hrrt_1']);
});

test('the sheet taken away mid-call ends the call', async () => {
  await show(deps());
  await act(async () => { FakeSocket.all[0].open(); });
  act(() => root.unmount());
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(stopped).toEqual([true]);
  root = createRoot(el);                            // afterEach unmounts again
});
