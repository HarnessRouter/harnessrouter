/** @jest-environment jsdom */
// The call bar in a voice setup's composer place, the text composer's box: between calls the model picker and a round
// green Start call; while one rings, Calling… and Hang up; live, where it stands, the microphone's level, the model it
// is on, Mute and a red Hang up; a failure said in the bar with Try again; nothing ever pops up.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/harness', () => ({ gwHeaders: () => ({}), basesDoc: jest.fn() }));

import type { CallAudio } from './callAudio';
import type { Placed, CallDeps } from './voiceCall';
import { CallBar, useVoiceCall } from './CallBar';
import { ANSWERED_MS } from './voiceCall';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState = 0; binaryType = ''; bufferedAmount = 0; closedWith: number | null = null;
  onopen: (() => void) | null = null; onmessage: ((m: { data: unknown }) => void) | null = null; onclose: ((e: { code: number }) => void) | null = null;
  sent: string[] = [];
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(d: unknown) { if (typeof d === 'string') this.sent.push(d); }
  text(e: unknown) { this.onmessage?.({ data: JSON.stringify(e) }); }
  close(code?: number) { this.closedWith = code ?? 1005; this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  bytes() { this.onmessage?.({ data: new ArrayBuffer(4800) }); }
  drop(code: number) { this.readyState = 3; this.onclose?.({ code }); }
}

let root: Root; let el: HTMLElement;
const over: (string | null)[] = [];
const placed: string[] = [];
const asked: (string | null)[] = [];
const voices: (string | null)[] = [];
function deps(o: { placed?: Placed; mic?: () => Promise<unknown> } = {}): CallDeps {
  const t = { enabled: true, stop() {} };
  return {
    getUserMedia: (() => (o.mic ? o.mic() : Promise.resolve({ getTracks: () => [t], getAudioTracks: () => [t] }))) as unknown as CallDeps['getUserMedia'],
    startAudio: async () => ({ play() {}, clear() {}, setMuted() {}, close() {}, level: () => 0.7 }) as CallAudio,
    placeCall: async (_h, _s, model, voice) => {
      asked.push(model ?? null); voices.push(voice ?? null);
      return o.placed || { ok: true, sid: 'sess_1', connectUrl: 'wss://v.example/c', token: 't', maxMinutes: 10, model: model || 'gpt-realtime-2.1', ...(voice ? { voice } : {}) };
    },
    endCall: () => {},
    events: (_s, _on, signal) => new Promise<void>((ok) => signal.addEventListener('abort', () => ok())),
    socket: (url) => new FakeSocket(url) as unknown as WebSocket,
  };
}
const pick = { model: '', voice: '', shown: '' };
function Bar({ d, off, fix }: { d: CallDeps; off?: boolean; fix?: React.ReactNode }) {
  const v = useVoiceCall({ harnessId: 'chrn_v', sid: () => null, model: () => pick.model, voice: () => pick.voice, deps: d,
    onPlaced: (s, m, vo) => placed.push(`${s} on ${m}${vo ? ` in ${vo}` : ''}`), onOver: (s) => over.push(s) });
  return <CallBar v={v} off={off} hint="Call Front desk" model={pick.model || 'gpt-realtime-2.1'} voice={pick.shown || undefined} brainFix={fix}
    picker={<div className="pg-opts in-bar" data-testid="picker"><button type="button" className="nw-pk">{pick.model || 'Same model'}</button></div>} />;
}
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
const q = (id: string) => el.querySelector<HTMLElement>(`[data-testid="${id}"]`);
async function draw(d: CallDeps, off?: boolean, fix?: React.ReactNode) {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<Bar d={d} off={off} fix={fix} />); });
}
const alerts = jest.fn();
beforeEach(() => {
  FakeSocket.all = []; over.length = 0; placed.length = 0; asked.length = 0; voices.length = 0; pick.model = ''; pick.voice = ''; pick.shown = '';
  for (const k of ['alert', 'confirm', 'prompt'] as const) (window as unknown as Record<string, unknown>)[k] = alerts;
});
afterEach(() => { act(() => root.unmount()); el.remove(); expect(alerts).not.toHaveBeenCalled(); });

test('between calls the bar is the text composer’s box: what it does, the model picker, and a round green Start call', async () => {
  await draw(deps());
  const bar = q('call-bar')!;
  expect(bar.className).toBe('uac-composer call-bar');
  expect(bar.getAttribute('data-phase')).toBe('idle');
  // the top line says what the bar does where a text box's words are; it is not a field
  expect(bar.querySelector('.call-top')!.textContent).toBe('Call Front desk');
  expect(el.querySelector('textarea, input')).toBeNull();
  // the row: the picker at its left, then the call button where the send button is
  const row = bar.querySelector('.uac-composer-row')!;
  expect(Array.from(row.children).map((c) => c.getAttribute('data-testid') || c.className))
    .toEqual(['picker', 'uac-composer-sp', 'call-start']);
  const b = q('call-start') as HTMLButtonElement;
  expect([b.className, b.getAttribute('aria-label'), b.getAttribute('title')]).toEqual(['call-c go', 'Start call', 'Start call']);
  expect(b.querySelector('svg')).not.toBeNull();
});

test('each call is placed on the model chosen beside it, and says while it is on which one that is', async () => {
  pick.model = 'gemini-3.8-live';
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(asked).toEqual(['gemini-3.8-live']);
  expect(placed).toEqual(['sess_1 on gemini-3.8-live']);
  // no picker during a call: the model it is on, in the picker's place, as words
  expect(q('picker')).toBeNull();
  expect(q('call-model')!.textContent).toBe('gemini-3.8-live');
  expect(q('call-model')!.tagName).toBe('SPAN');
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].bytes(); });
  expect(q('call-model')!.textContent).toBe('gemini-3.8-live');
  await act(async () => { (q('call-hangup') as HTMLButtonElement).click(); });
  // the picker is back once the call is over
  expect(q('picker')).not.toBeNull();
  expect(q('call-model')).toBeNull();
  // with nothing chosen, the call names none: the setup's own model
  pick.model = '';
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(asked).toEqual(['gemini-3.8-live', null]);
});

test('a call is placed in the voice chosen beside the model, and says while it is on which voice that is', async () => {
  pick.model = 'gemini-3.8-live'; pick.voice = 'Kore'; pick.shown = 'Kore';
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect([asked, voices]).toEqual([['gemini-3.8-live'], ['Kore']]);
  expect(placed).toEqual(['sess_1 on gemini-3.8-live in Kore']);
  // the model and the voice it is on, in the picker's place, as words: the voice quieter, after the model
  expect(q('call-model')!.querySelector('b')!.textContent).toBe('gemini-3.8-live');
  expect(q('call-voice')!.textContent).toBe('·\u00a0Kore');
  expect(q('call-model')!.getAttribute('title')).toBe('This call is on gemini-3.8-live, in the voice Kore');
  await act(async () => { (q('call-hangup') as HTMLButtonElement).click(); });
  // the setup's own voice, left to the service: the bar says the one placing it answered, capitalised as a name
  pick.voice = ''; pick.shown = '';
  const d = deps({ placed: { ok: true, sid: 'sess_1', connectUrl: 'wss://v.example/c', token: 't', maxMinutes: 10, model: 'gpt-realtime-2.1', voice: 'marin' } });
  act(() => root.unmount()); el.remove();
  await draw(d);
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(voices).toEqual(['Kore', null]);
  expect(q('call-voice')!.textContent).toBe('·\u00a0Marin');
});

test('a call: calling, then live with its length and the microphone’s level, Mute, and Hang up back to Start call', async () => {
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(placed).toEqual(['sess_1 on gpt-realtime-2.1']);
  expect(q('call-state')!.textContent).toBe('Calling…');
  // calling: Hang up is the only button, so nothing beside it reads as answer or decline; the call can be let go
  // before it is answered
  expect(Array.from(el.querySelectorAll('.call-row button')).map((b) => b.getAttribute('data-testid'))).toEqual(['call-hangup']);
  expect(q('call-mute')).toBeNull();
  expect(q('call-start')).toBeNull();
  expect([q('call-hangup')!.getAttribute('aria-label'), q('call-hangup')!.className]).toEqual(['Hang up', 'call-c end']);
  expect(document.activeElement).toBe(q('call-hangup'));             // the focus followed the action
  await act(async () => { FakeSocket.all[0].open(); FakeSocket.all[0].bytes(); });
  expect(q('call-state')!.textContent).toBe('Live');
  expect(q('call-clock')!.textContent).toBe('0:00');
  expect(q('call-level')).not.toBeNull();
  expect(Array.from(el.querySelectorAll('.call-row button')).map((b) => b.getAttribute('data-testid'))).toEqual(['call-mute', 'call-hangup']);
  // live: the dot, Live and its length, and the level on the top line; the model, Mute and Hang up on the row
  expect(Array.from(el.querySelector('.call-top')!.children).map((c) => c.getAttribute('data-testid') || c.className))
    .toEqual(['dot ok', 'call-state', 'call-clock', 'call-level', 'call-type']);
  const row = el.querySelector('.call-bar .uac-composer-row')!;
  expect(Array.from(row.querySelectorAll('[data-testid]')).map((c) => c.getAttribute('data-testid'))).toEqual(['call-model', 'call-mute', 'call-hangup']);
  const mute = q('call-mute') as HTMLButtonElement;
  expect(mute.className).toBe('call-c neutral');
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
  // the same box: the words on its top line, the picker still at the row's left, Try again the green button
  expect(q('call-error')!.parentElement!.className).toBe('call-top');
  expect(q('picker')).not.toBeNull();
  expect([q('call-again')!.getAttribute('aria-label'), q('call-again')!.className]).toEqual(['Try again', 'call-c go']);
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

// ── a question the call puts on the caller's screen (UEP #944): the task conversation's own card, above the bar ──

const CHOICE = { id: 'inreq_1', kind: 'choice', prompt: 'Which day works?', title: 'Booking',
  options: [{ id: 'mon', label: 'Monday', description: 'Morning' }, { id: 'tue', label: 'Tuesday' }] };
const FORM = { id: 'inreq_f', kind: 'form', prompt: 'Your booking', title: 'Your booking', questions: [
  { id: 'q1', kind: 'confirm', header: 'Go', prompt: 'Book it now?' },
  { id: 'q2', kind: 'number', header: 'Guests', prompt: 'How many guests?', min: 1, max: 8 },
  { id: 'q3', kind: 'free_text', header: 'Notes', prompt: 'Anything else?' }] };
async function onCall() {
  await draw(deps());
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  const ws = FakeSocket.all[0];
  await act(async () => { ws.open(); ws.text({ type: 'realtime.session.resume_token', token: 'r' }); ws.text({ type: 'realtime.session.live' }); });
  return ws;
}
const say = async (ws: FakeSocket, e: unknown) => { await act(async () => { ws.text(e); }); };
const card = () => el.querySelector<HTMLElement>('.input-request');
const radio = (name: string) => Array.from(el.querySelectorAll<HTMLButtonElement>('[role="radio"]')).find((r) => r.textContent?.includes(name))!;
const button = (name: string) => Array.from(el.querySelectorAll<HTMLButtonElement>('button')).find((b) => b.textContent === name || b.getAttribute('aria-label') === name)!;
const answers = (ws: FakeSocket) => ws.sent.map((d) => JSON.parse(d)).filter((e) => e.type === 'realtime.input_response');

test('a question during a call is the task’s question card, right above the bar, and the call’s controls stay usable', async () => {
  const ws = await onCall();
  expect(card()).toBeNull();
  await say(ws, { type: 'realtime.input_request', item: CHOICE });
  // the same card a task conversation shows: its chip, title, question and lettered rows
  expect(card()!.querySelector('.ir-chip')!.textContent).toBe('Asking a question');
  expect(card()!.querySelector('.ir-title')!.textContent).toBe('Booking');
  expect(card()!.querySelector('.ir-q')!.textContent).toBe('Which day works?');
  expect(Array.from(el.querySelectorAll('[role="radio"]')).map((r) => r.textContent)).toEqual(['AMondayMorning', 'BTuesday']);
  // above the bar, not in it
  expect(card()!.nextElementSibling).toBe(q('call-bar'));
  expect(q('call-bar')!.contains(card())).toBe(false);
  // Mute, the typed words and Hang up do not wait on it
  for (const id of ['call-mute', 'call-hangup', 'call-type']) expect((q(id) as HTMLButtonElement | HTMLInputElement).disabled).toBe(false);
  await act(async () => { (q('call-mute') as HTMLButtonElement).click(); });
  expect(q('call-mute')!.getAttribute('aria-pressed')).toBe('true');
  expect(card()).not.toBeNull();
});

test('one tap answers a choice on the call, and the card waits for the call to take it', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: CHOICE });
  await act(async () => { radio('Tuesday').click(); });
  expect(answers(ws)).toEqual([{ type: 'realtime.input_response', input_request_id: 'inreq_1', answer: 'tue' }]);
  // on its way: nothing more to press on the card
  expect(Array.from(card()!.querySelectorAll('button')).every((b) => b.disabled)).toBe(true);
});

test('no letter key answers a yes or no on a call; a click does', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: { id: 'inreq_c', kind: 'confirm', prompt: 'Cancel the booking?' } });
  for (const at of [card()!.querySelector('form')!, radio('Yes'), radio('No')]) for (const key of ['a', 'b', 'y', 'n']) {
    await act(async () => { at.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })); });
  }
  expect(answers(ws)).toEqual([]);
  await act(async () => { radio('No').click(); });
  expect(answers(ws)).toEqual([{ type: 'realtime.input_response', input_request_id: 'inreq_c', answer: 'no' }]);
});

test('a form is answered question by question and sent once, as answers; Skip is sent as null', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: FORM });
  expect(card()!.querySelector('.ir-of')!.textContent).toBe('1 of 3');
  await act(async () => { radio('Yes').click(); });
  expect(card()!.querySelector('.ir-of')!.textContent).toBe('2 of 3');
  expect(answers(ws)).toEqual([]);
  await act(async () => { button('Skip').click(); });
  await act(async () => { button('Skip').click(); });
  expect(answers(ws)).toEqual([{ type: 'realtime.input_response', input_request_id: 'inreq_f', answers: { q1: 'yes', q2: null, q3: null } }]);
  // a single question skipped
  await say(ws, { type: 'realtime.input_request', item: { ...CHOICE, id: 'inreq_s' } });
  await act(async () => { button('Skip').click(); });
  expect(answers(ws).at(-1)).toEqual({ type: 'realtime.input_response', input_request_id: 'inreq_s', answer: null });
});

test('an answer that did not fit says why on the card, under the question it names, and the question can be answered again', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: FORM });
  await act(async () => { radio('Yes').click(); });
  const box = el.querySelector<HTMLInputElement>('[role="spinbutton"]')!;
  await act(async () => { box.focus(); });
  // React reads the native value setter; set it, then say it changed
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(box, '3');
    box.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => { button('Next').click(); });
  await act(async () => { button('Skip').click(); });
  expect(answers(ws)).toHaveLength(1);
  await say(ws, { type: 'realtime.input_response.refused', input_request_id: 'inreq_f', code: 'input_response_invalid', param: 'answers.q2', message: 'The table seats 2 at most tonight.' });
  // back on the question it named, its words where an out-of-range number's are, and the card answerable again
  expect(card()!.querySelector('.ir-q')!.textContent).toBe('How many guests?');
  const hint = card()!.querySelector('.ir-hint.bad')!;
  expect([hint.textContent, hint.getAttribute('role')]).toEqual(['The table seats 2 at most tonight.', 'alert']);
  expect(el.querySelector('[role="spinbutton"]')!.getAttribute('aria-invalid')).toBe('true');
  expect(button('Next').disabled).toBe(false);
  expect(card()!.querySelector('.ir-chip')!.textContent).toBe('Asking a question');
});

test('the answer taken shows the card answered, with the answer in words, then it closes', async () => {
  jest.useFakeTimers();
  try {
    const ws = await onCall();
    await say(ws, { type: 'realtime.input_request', item: CHOICE });
    await act(async () => { radio('Tuesday').click(); });
    await say(ws, { type: 'realtime.input_response.done', input_request_id: 'inreq_1', answers: { answer: 'tue' }, told: 'Tuesday' });
    expect(card()!.querySelector('.ir-chip')!.textContent).toBe('Answered');
    expect(card()!.querySelector('.ir-q')!.textContent).toBe('Which day works?');
    expect(card()!.querySelector('.ir-said')!.textContent).toBe('Tuesday');
    expect(card()!.querySelector('button')).toBeNull();
    await act(async () => { jest.advanceTimersByTime(ANSWERED_MS); });
    expect(card()).toBeNull();
    expect(q('call-hangup')).not.toBeNull();             // the call goes on
  } finally { jest.useRealTimers(); }
});

test('the card goes when the call closes the question, and when the call ends', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: CHOICE });
  // asked again in its place: the new question
  await say(ws, { type: 'realtime.input_request.closed', input_request_id: 'inreq_1', reason: 'replaced' });
  expect(card()).toBeNull();
  await say(ws, { type: 'realtime.input_request', item: { ...CHOICE, id: 'inreq_2', prompt: 'Which time works?' } });
  expect(card()!.querySelector('.ir-q')!.textContent).toBe('Which time works?');
  await say(ws, { type: 'realtime.session.ended', reason: 'hangup' });
  expect(card()).toBeNull();
  expect(q('call-start')).not.toBeNull();
});

test('a question’s card says nothing of how the call is carried', async () => {
  const ws = await onCall();
  await say(ws, { type: 'realtime.input_request', item: FORM });
  expect(card()!.textContent).not.toMatch(/gateway|runner|relay|socket|realtime|engine|sandbox|input_request/i);
});

test('a call on a voice model with no brain model is refused in the service’s words, with the way to Settings after them', async () => {
  const said = 'Choose a brain model in this agent’s settings before calling on gpt-live-1.2.';
  const fix = <a href="/studio/chrn_v?tab=settings&layer=harness" data-testid="fix">Open Settings</a>;
  await draw(deps({ placed: { ok: false, error: said, retry: true, fix: 'brain' } }), false, fix);
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  // in the bar's own error place, on its top line: the words, then the way on; the picker beside it, Try again green
  expect(q('call-error')!.textContent).toBe(`${said} Open Settings`);
  expect(q('call-error')!.contains(q('fix'))).toBe(true);
  expect(q('call-error')!.parentElement!.className).toBe('call-top');
  expect(q('picker')).not.toBeNull();
  expect(q('call-again')).not.toBeNull();
  act(() => root.unmount()); el.remove();
  // any other refusal: no way to Settings
  await draw(deps({ placed: { ok: false, error: 'The call could not be placed.', retry: true } }), false, fix);
  await act(async () => { (q('call-start') as HTMLButtonElement).click(); });
  await flush();
  expect(q('call-error')!.textContent).toBe('The call could not be placed.');
  expect(q('fix')).toBeNull();
});
