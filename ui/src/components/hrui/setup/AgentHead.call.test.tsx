/** @jest-environment jsdom */
// The setup's bar has no Call, on any base (Richard 11-30): a voice setup is called from its task, where the composer
// would be (call/CallBar.tsx), and a text setup takes no call at all.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/link', () => ({ __esModule: true, default: ({ children, ...p }: { children: React.ReactNode }) => <a {...p}>{children}</a> }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/cloud-upload', () => ({ listTargets: () => new Promise(() => {}), statusOne: () => new Promise(() => {}) }));

import { AgentHead } from './parts';
import type { SetupRow } from '../setups';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const row = (base: string, baseName: string) =>
  ({ h: { id: 'chrn_0123456789abcdef', name: 'Neo', base, defaultModel: '' }, baseName, conn: 'none' }) as unknown as SetupRow;
let root: Root; let el: HTMLElement;
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

test.each([['realtime', 'Realtime Harness'], ['hermes', 'Hermes']])('no Call on the bar of a %s setup', (base, name) => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  act(() => { root.render(<AgentHead r={row(base, name)} tab="tasks" onTab={() => {}} onSetUpApp={() => {}} />); });
  expect(document.querySelector('[data-testid="voice-call-button"]')).toBeNull();
  const words = Array.from(document.querySelectorAll('.ag-right button')).map((b) => b.getAttribute('aria-label') || b.textContent);
  expect(words).not.toContain('Call');
  expect(words).toContain('Connect your app');
});
