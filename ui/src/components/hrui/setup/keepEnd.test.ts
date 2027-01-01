/** @jest-environment jsdom */
import { keepEnd } from './keepEnd';

let fire: (() => void)[] = [];
const was = globalThis.ResizeObserver;
beforeEach(() => {
  fire = [];
  globalThis.ResizeObserver = class { constructor(f: () => void) { fire.push(f); } observe() {} disconnect() { fire = []; } } as unknown as typeof ResizeObserver;
});
afterEach(() => { globalThis.ResizeObserver = was; });

/** a scroller of `high` px of conversation in `room` px, at `top` */
function pane(high: number, room: number, top: number) {
  const el = document.createElement('div'), s = { high, room, top };
  Object.defineProperties(el, {
    scrollHeight: { get: () => s.high }, clientHeight: { get: () => s.room },
    scrollTop: { get: () => s.top, set: (v: number) => { s.top = Math.max(0, Math.min(s.high - s.room, v)); } },
  });
  return { el, s, scrolled: () => el.dispatchEvent(new Event('scroll')), resized: () => fire.forEach((f) => f()) };
}

test('a card that shortens the conversation leaves its end in sight', () => {
  const p = pane(966, 714, 252);
  keepEnd(p.el);
  p.s.high = 1080; p.s.room = 444;      // the answer's last words and the card, in one go
  p.scrolled();                         // the last follow's own event, after the card is there
  p.resized();
  expect(p.s.top).toBe(636);
  p.s.room = 398; p.resized();          // the card gets its full height
  expect(p.s.top).toBe(682);
});

test('a conversation a person scrolled up stays where they left it', () => {
  const p = pane(966, 714, 252);
  keepEnd(p.el);
  p.el.scrollTop = 40; p.scrolled();
  p.s.room = 444; p.resized();
  expect(p.s.top).toBe(40);
});

test('more room moves nothing, and back at the end it is followed again', () => {
  const p = pane(1080, 444, 100);
  keepEnd(p.el);
  p.s.room = 714; p.resized();
  expect(p.s.top).toBe(100);
  p.el.scrollTop = 1080; p.scrolled();
  p.s.room = 444; p.resized();
  expect(p.s.top).toBe(636);
});

test('let go, it moves nothing', () => {
  const p = pane(966, 714, 252), off = keepEnd(p.el);
  off();
  p.s.room = 444; p.resized();
  expect(p.s.top).toBe(252);
});
