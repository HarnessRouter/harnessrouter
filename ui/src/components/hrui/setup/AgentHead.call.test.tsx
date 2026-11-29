/** @jest-environment jsdom */
// Call sits on the setup's bar only where this instance serves voice calls (the page passes onCall then): first of
// the bar's actions, with its words as its name, so it folds to its icon on a phone like the others.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/link', () => ({ __esModule: true, default: ({ children, ...p }: { children: React.ReactNode }) => <a {...p}>{children}</a> }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/cloud-upload', () => ({ listTargets: () => new Promise(() => {}), statusOne: () => new Promise(() => {}) }));

import { AgentHead } from './parts';
import type { SetupRow } from '../setups';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const ROW = { h: { id: 'chrn_0123456789abcdef', name: 'Neo', base: 'hermes', defaultModel: 'gpt-5.4' }, baseName: 'Hermes', conn: 'none' } as unknown as SetupRow;
let root: Root; let el: HTMLElement;
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

function draw(onCall?: () => void) {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  act(() => { root.render(<AgentHead r={ROW} tab="tasks" onTab={() => {}} onSetUpApp={() => {}} onCall={onCall} />); });
}

test('no Call where this instance serves no voice calls', () => {
  draw();
  expect(document.querySelector('[data-testid="voice-call-button"]')).toBeNull();
});

test('Call is the bar’s first action, named in words, and opens the call', () => {
  const onCall = jest.fn();
  draw(onCall);
  const b = document.querySelector<HTMLButtonElement>('[data-testid="voice-call-button"]')!;
  expect(b.getAttribute('aria-label')).toBe('Call');
  expect(b.querySelector('.ag-act-l')!.textContent).toBe('Call');
  expect(b.querySelector('svg')).not.toBeNull();
  expect(document.querySelector('.ag-right')!.firstElementChild).toBe(b);
  act(() => { b.click(); });
  expect(onCall).toHaveBeenCalledTimes(1);
});
