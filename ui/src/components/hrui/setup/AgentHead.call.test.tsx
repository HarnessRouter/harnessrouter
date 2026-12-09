/** @jest-environment jsdom */
// The setup's bar has no Call, on any base (Richard 11-30): a voice setup is called from its task, where the composer
// would be (call/CallBar.tsx), and a text setup takes no call at all.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('next/link', () => ({ __esModule: true, default: ({ children, ...p }: { children: React.ReactNode }) => <a {...p}>{children}</a> }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/cloud-upload', () => ({ listTargets: () => new Promise(() => {}), statusOne: () => new Promise(() => {}) }));

import { AgentHead, StackPanel } from './parts';
import type { SetupRow } from '../setups';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const row = (base: string, baseName: string, defaultModel = '') =>
  ({ h: { id: 'chrn_0123456789abcdef', name: 'Neo', base, defaultModel }, baseName, conn: 'none' }) as unknown as SetupRow;
let root: Root; let el: HTMLElement;
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

test.each([['realtime', 'Realtime Harness'], ['hermes', 'Hermes']])('no Call on the bar of a %s setup', (base, name) => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  act(() => { root.render(<AgentHead r={row(base, name)} tab="tasks" onTab={() => {}} />); });
  expect(document.querySelector('[data-testid="voice-call-button"]')).toBeNull();
  const words = Array.from(document.querySelectorAll('.ag-right button')).map((b) => b.getAttribute('aria-label') || b.textContent);
  expect(words).not.toContain('Call');
  // the bar's one action is Deploy to Cloud, the primary one; Connect your app is in Publish and the Agent stack
  expect(words).not.toContain('Connect your app');
  expect(document.querySelector('.ag-right .dc-b.primary')).not.toBeNull();
});

// While a task is open, the bar and the Agent stack name its latest turn's or call's model (the page hands it over from
// the task), not the setup's own: a call on gpt-realtime-2.1 on a setup of gemini-3.8-live read gemini-3.8-live in both.
jest.mock('./harnessMemories', () => ({ useHarnessMemories: () => null }));
const voiceRow = () => {
  const { rowOf } = jest.requireActual('../setups') as typeof import('../setups');
  return rowOf({ id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: 'gemini-3.8-live', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1 } as never,
    'Realtime Harness', [], false);
};
const brickLabel = () => Array.from(document.querySelectorAll('.iso-wrap [data-tw="model"] text')).map((t) => t.textContent).join(' ');

test('the bar names the open task’s model, else the setup’s own', () => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  act(() => { root.render(<AgentHead r={row('realtime', 'Realtime Harness', 'gemini-3.8-live')} tab="tasks" onTab={() => {}} taskModel="gpt-realtime-2.1" />); });
  expect(document.querySelector('.ag-l2')!.textContent).toBe('Realtime Harness·gpt-realtime-2.1');
  act(() => { root.render(<AgentHead r={row('realtime', 'Realtime Harness', 'gemini-3.8-live')} tab="tasks" onTab={() => {}} taskModel="" />); });
  expect(document.querySelector('.ag-l2')!.textContent).toBe('Realtime Harness·gemini-3.8-live');
});

test('the Agent stack’s Model row and its model brick name the open task’s model, else the setup’s own', () => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  act(() => { root.render(<StackPanel r={voiceRow()} off={false} onToggle={() => {}} taskModel="gpt-realtime-2.1" />); });
  expect(document.querySelector('.zr[data-zone="mdl"] .zr-v')!.textContent).toBe('gpt-realtime-2.1');
  expect(brickLabel()).toContain('gpt-realtime-2.1');
  expect(brickLabel()).not.toContain('gemini');
  act(() => { root.render(<StackPanel r={voiceRow()} off={false} onToggle={() => {}} />); });
  expect(document.querySelector('.zr[data-zone="mdl"] .zr-v')!.textContent).toBe('gemini-3.8-live');
  expect(brickLabel()).toContain('gemini-3.8-live');
});
