/** @jest-environment jsdom */
// The call bar in a voice setup's composer place: Start call between calls; while one is on, where it stands, the
// microphone's level, Mute and Hang up; a failure said in the bar with Try again; nothing ever pops up.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/harness', () => ({ gwHeaders: () => ({}), basesDoc: jest.fn() }));

import type { CallAudio } from './callAudio';
import type { Placed, CallDeps } from './voiceCall';
import { CallBar, useVoiceCall } from './CallBar';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState = 0; binaryType = ''; bufferedAmount = 0; closedWith: number | null = null;
  onopen: (() => void) | null = null; onmessage: ((m: { data: unknown }) => void) | null = null; onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send() { /* sent */ }
  close(code?: number) { this.closedWith = code ?? 1005; this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  bytes() { this.onmessage?.({ data: new ArrayBuffer(4800) }); }
  drop(code: number) { this.readyState = 3; this.onclose?.({ code }); }
}

let root: Root; let el: HTMLElement;
const over: (string | null)[] = [];
const placed: string[] = [];
function deps(o: { placed?: Placed; mic?: () => Promise<unknown> } = {}): CallDeps {
  const t = { enabled: true, stop() {} };
  return {
    getUserMedia: (() => (o.mic ? o.mic() : Promise.resolve({ getTracks: () => [t], getAudioTracks: () => [t] }))) as unknown as CallDeps['getUserMedia'],
    startAudio: async () => ({ play() {}, clear() {}, setMuted() {}, close() {}, level: () => 0.7 }) as CallAudio,
    placeCall: async () => o.placed || { ok: true, sid: 'sess_1', connectUrl: 'wss://v.example/c', token: 't', maxMinutes: 10 },
    endCall: () => {},
    events: (_s, _on, signal) => new Promise<void>((ok) => signal.addEventListener('abort', () => ok())),
    socket: (url) => new FakeSocket(url) as unknown as WebSocket,
  };
}
function Bar({ d, off }: { d: CallDeps; off?: boolean }) {
  const v = useVoiceCall({ harnessId: 'chrn_v', sid: () => null, deps: d, onPlaced: (s) => placed.push(s), onOver: (s) => over.push(s) });
  return <CallBar v={v} off={off} />;
}
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
const q = (id: string) => el.querySelector<HTMLElement>(`[data-testid="${id}"]`);
async function draw(d: CallDeps, off?: boolean) {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<Bar d={d} off={off} />); });
}
const alerts = jest.fn();
beforeEach(() => {
  FakeSocket.all = []; over.length = 0; placed.length = 0;
  for (const k of ['alert', 'confirm', 'prompt'] as const) (window as unknown as Record<string, unknown>)[k] = alerts;
});
afterEach(() => { act(() => root.unmount()); el.remove(); expect(alerts).not.toHaveBeenCalled(); });

test('between calls the composer’s place holds one action: Start call, primary, with a phone', async () => {
  await draw(deps());
  const b = q('call-start') as HTMLButtonElement;
  expect(b.textContent).toBe('Start call');
  expect(b.className).toContain('btn primary');
  expect(b.querySelector('svg')).not.toBeNull();
  expect(el.querySelector('textarea')).toBeNull();
  expect(q('call-bar')).toBeNull();
});

test('a call: connecting, then live with its length and the microphone’s level, Mute, and Hang up back to Start call', async () => {
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(placed).toEqual(['sess_1']);
  expect(q('call-state')!.textContent).toBe('Connecting…');
  expect((q('call-mute') as HTMLButtonElement).disabled).toBe(true);
  expect(q('call-hangup')!.getAttribute('aria-label')).toBe('Hang up');
  expect(document.activeElement).toBe(q('call-hangup'));             // the focus followed the action
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].bytes(); });
  expect(q('call-state')!.textContent).toBe('Live');
  expect(q('call-clock')!.textContent).toBe('0:00');
  expect(q('call-level')).not.toBeNull();
  const mute = q('call-mute') as HTMLButtonElement;
  expect([mute.disabled, mute.getAttribute('aria-pressed'), mute.getAttribute('aria-label')]).toEqual([false, 'false', 'Mute']);
  await act(async () => { mute.click(); });
  expect([mute.getAttribute('aria-pressed'), mute.getAttribute('aria-label'), q('call-state')!.textContent]).toEqual(['true', 'Unmute', 'Muted']);
  expect(q('call-level')).toBeNull();
  // every control keeps its words as its name, for the phone's icon-only bar
  for (const b of Array.from(el.querySelectorAll('.call-bar button'))) expect(b.getAttribute('aria-label')).toBeTruthy();
  await act(async () => { (q('call-hangup') as HTMLButtonElement).click(); });
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  expect(q('call-start')).not.toBeNull();
  expect(q('call-why')).toBeNull();                                  // a hang-up of your own needs no words
  expect(over).toEqual(['sess_1']);
  expect(document.activeElement).toBe(q('call-start'));
});

test('a refused microphone is said in the bar, with Try again; Dismiss brings Start call back', async () => {
  await draw(deps({ mic: () => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' })) }));
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(q('call-error')!.textContent).toMatch(/^Microphone access is blocked/);
  expect(q('call-error')!.getAttribute('role')).toBe('alert');
  expect(q('call-again')!.textContent).toBe('Try again');
  expect(over).toEqual([null]);
  await act(async () => { (q('call-dismiss') as HTMLButtonElement).click(); });
  expect(q('call-start')).not.toBeNull();
});

test('a call refused for good has no Try again; one whose connection is lost has', async () => {
  await draw(deps({ placed: { ok: false, error: 'Calls are turned off on this instance.', retry: false } }));
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(q('call-error')!.textContent).toBe('Calls are turned off on this instance.');
  expect(q('call-again')).toBeNull();
  act(() => root.unmount()); el.remove();

  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].bytes(); FakeSocket.all[0].drop(1006); });
  expect(q('call-error')!.textContent).toBe('The connection was lost.');
  expect(q('call-again')).not.toBeNull();
});

test('a call the other side ended says why above Start call', async () => {
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].onmessage?.({ data: JSON.stringify({ type: 'realtime.session.ended', reason: 'budget' }) }); });
  expect(q('call-why')!.textContent).toBe('The call reached its 10-minute limit.');
  expect(q('call-start')).not.toBeNull();
});

test('an instance that takes no calls says so in the composer’s place', async () => {
  await draw(deps(), true);
  expect(q('call-off')!.textContent).toBe('Calls are turned off on this instance.');
  expect(q('call-start')).toBeNull();
});

test('the bar going away ends the call', async () => {
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  act(() => root.unmount());
  expect(FakeSocket.all[0].closedWith).toBe(1000);
  root = createRoot(el);
});
