/** @jest-environment jsdom */
// Start: the box is the first way, with its demo tasks as buttons right under it; the other two ways open their
// guides. After a demo task types its sentence, the cursor goes where the person can act next.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/harness', () => ({ ...jest.requireActual('@/lib/harness'), useBases: () => null, useModelCatalog: () => null }));
jest.mock('./start/Handoff', () => ({ Handoff: ({ kind }: { kind: string }) => <div id="handoff">{kind}</div> }));
jest.mock('./NewSetup', () => ({ NewSetup: () => <div id="newsetup" /> }));

import { StartPage } from './StartPage';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await Promise.resolve(); }); };
const click = async (n: Element | null) => { await act(async () => { (n as HTMLElement).click(); }); await flush(); };
const box = () => el.querySelector('#stAsk') as HTMLTextAreaElement;

beforeEach(async () => {
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<StartPage />); });
  await flush();
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('the box is the first way: no card of its own, and two ways that start from your own code', () => {
  expect(el.querySelector('.sg-main')).toBeNull();
  expect(el.querySelectorAll('.sg-tiles .sg-side').length).toBe(2);
});

test('the line beside the demo tasks says what picking one does (this edition has no guided tour)', () => {
  expect(el.querySelector('#sgPicksL')?.textContent).toBe('Or pick an agent to build');
  // each demo task is named by the setup it makes
  expect(Array.from(el.querySelectorAll('.sg-picks .td-list button b')).map((b) => b.textContent)).toEqual(['Product images', 'Contract review', 'Safety check']);
});

test('this edition is not the hosted service: no Cloud, no showcase link, no tour marks', () => {
  expect(el.textContent).not.toContain('Cloud');
  expect(el.querySelector('a[href*="community"], .sg-more')).toBeNull();
  expect(el.querySelector('[data-tour]')).toBeNull();
});

test("a demo task's own button still starts that demo, not the box", async () => {
  const demo = el.querySelector('.sg-picks .td-list button');
  expect(demo).not.toBeNull();
  await click(demo);
  expect(document.activeElement).not.toBe(box());
});

test('the other two ways still open their guides', async () => {
  const sides = el.querySelectorAll('.sg-side');
  await click(sides[0]);
  expect(el.querySelector('#handoff')?.textContent).toBe('new');
});

describe('after a demo task types its sentence', () => {
  const realWidth = window.innerWidth;
  const realMM = window.matchMedia;
  beforeEach(() => {   // reduced motion: the sentence lands at once, so the end of the typing is one tick away
    window.matchMedia = ((q: string) => ({ matches: q.includes('reduce'), media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  });
  afterEach(() => {
    Object.defineProperty(window, 'innerWidth', { value: realWidth, configurable: true });
    window.matchMedia = realMM;
  });
  const typed = async () => {
    await click(el.querySelector('.sg-picks .td-list button'));
    await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
    await flush();
  };

  test('on a phone the cursor moves to Continue, now that it can be pressed', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    await typed();
    const go = el.querySelector('#stAskGo') as HTMLButtonElement;
    expect(go.disabled).toBe(false);
    expect(document.activeElement).toBe(go);
  });

  test('on a wider screen the cursor goes to the end of the sentence in the box', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true });
    await typed();
    expect(document.activeElement).toBe(box());
    expect(box().value.length).toBeGreaterThan(0);
    expect(box().selectionStart).toBe(box().value.length);
  });
});
