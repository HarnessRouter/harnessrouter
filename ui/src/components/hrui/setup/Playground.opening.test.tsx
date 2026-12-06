/** @jest-environment jsdom */
// Opening a past task: a skeleton while its record is being read, the read's failure said with Try
// again, and the task itself once it has been read. A task that was read and holds no message (a call
// that ended before anyone spoke) is open and empty, with the box to write in: it used to show the
// skeleton for ever, because "no message" was read as "not read yet" (a call placed by a script, opened
// in Chrome, 2026-12-02: ten minutes of skeleton).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, ModelCatalog } from '@/lib/harness';
import type { Msg } from '@/lib/conversation';

const mockConv = { msgs: [] as Msg[], loaded: false, loadFailed: false, reload: jest.fn() };
jest.mock('@/lib/conversation', () => ({
  isInternalOutput: () => false,
  useHarnessBus: () => {},
  useConversationTurn: () => ({
    msgs: mockConv.msgs, busy: false, stopping: false, liveSessionId: '', loaded: mockConv.loaded,
    send: async () => true, replay: () => () => {}, stop: () => {}, setMsgs: () => {},
    loadFailed: mockConv.loadFailed, reload: mockConv.reload,
  }),
}));
jest.mock('@/lib/chat', () => ({ loadSessionTurns: jest.fn(async () => ({ turns: [] })) }));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } } as ModelCatalog, failed: false, retry: () => {} }),
  oobModels: () => ['gpt-5.4'],
  oobDefaultModel: () => 'gpt-5.4',
  modelAvailability: () => 'yes',
}));
jest.mock('@/lib/providers', () => ({ providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Skel', () => ({
  Skel: ({ label }: { label: string }) => <div className="skel" aria-label={label} />, SkLine: () => null, SkThread: () => null,
}));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('../start/fork', () => ({
  inputHistory: async () => false, forkOffered: () => false, forkFiles: jest.fn(async () => []),
  forkInput: () => [], importedFirst: () => true, noteFork: jest.fn(),
}));
jest.mock('../start/build', () => ({ useBuildOf: () => null, noteFirstSid: jest.fn(), retryBuild: jest.fn() }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
jest.mock('./AgentTurns', () => ({ AgentTurns: () => <div className="turns" />, harnessMark: () => ({ mark: null, motion: null }) }));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div className="pane">{children}{composer}</div>,
  AgentComposer: (p: { value: string; onChange: (v: string) => void; placeholder?: string }) => (
    <textarea aria-label="message" placeholder={p.placeholder} value={p.value} onChange={(e) => p.onChange(e.target.value)} />
  ),
}), { virtual: true });

import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = { id: 'chrn_t', name: 'Support', base: 'hermes', defaultModel: 'gpt-5.4', systemPrompt: 'x', mcpServers: [], skills: [], createdAt: 1 } as unknown as CustomHarness;
const ASKED = { role: 'user', content: 'What is two plus three?' } as unknown as Msg;

let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
async function open(slot: Partial<Slot>) {
  await act(async () => {
    root.render(<Playground r={rowOf(H, 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
const skeleton = () => el.querySelector('.skel[aria-label="Opening the task"]');
const box = () => el.querySelector('textarea[aria-label="message"]') as HTMLTextAreaElement | null;

beforeEach(() => {
  sessionStorage.clear();
  Object.assign(mockConv, { msgs: [], loaded: false, loadFailed: false });
  mockConv.reload.mockClear();
  el = document.createElement('div');
  el.id = 'hrui';
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a past task is a skeleton while its record is being read', async () => {
  await open({ key: 'old', resume: 'hsess_old' });
  expect(skeleton()).not.toBeNull();
  expect(box()).toBeNull();
});

test('a past task that was read and holds no message is open and empty, not a skeleton', async () => {
  mockConv.loaded = true;
  await open({ key: 'old', resume: 'hsess_silent_call' });
  expect(skeleton()).toBeNull();
  expect(el.querySelector('[role="alert"]')).toBeNull();
  expect(box()).not.toBeNull();                          // somewhere to write, and to call from
  expect(box()?.placeholder).toBe('Send Support a task to test…');
});

test('a past task with its messages is drawn once they are there, read or not', async () => {
  mockConv.msgs = [ASKED];
  await open({ key: 'old', resume: 'hsess_old' });
  expect(skeleton()).toBeNull();
  expect(box()?.placeholder).toBe('Follow up…');
});

test('a read that failed is said with Try again, and is neither a skeleton nor an empty task', async () => {
  mockConv.loadFailed = true;
  await open({ key: 'old', resume: 'hsess_old' });
  expect(skeleton()).toBeNull();
  expect(box()).toBeNull();
  expect(el.querySelector('[role="alert"]')?.textContent).toContain('This task could not be read just now.');
  const again = Array.from(el.querySelectorAll('[role="alert"] button')).find((b) => b.textContent === 'Try again') as HTMLButtonElement;
  act(() => { again.click(); });
  expect(mockConv.reload).toHaveBeenCalledTimes(1);
});

test('a new task is never a skeleton', async () => {
  await open({ key: 'n1' });
  expect(skeleton()).toBeNull();
  expect(box()).not.toBeNull();
});
