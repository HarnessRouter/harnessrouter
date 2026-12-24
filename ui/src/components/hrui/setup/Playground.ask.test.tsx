/** @jest-environment jsdom */
// A task that ended on a question (Tasks 3.2, UEP #944): the card above the box, the box saying a reply of your own
// works too, and an answer sent as one input_response carrying the card's {answer} or {answers}.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, ModelCatalog } from '@/lib/harness';
import type { InputRequest, Msg } from '@/lib/conversation';

const mockConv = { msgs: [] as Msg[], loaded: true, loadFailed: false, reload: jest.fn(), send: jest.fn(async () => true),
  answerFailed: null as { id: string; message: string; param: string } | null };
jest.mock('@/lib/conversation', () => ({
  isInternalOutput: () => false,
  useHarnessBus: () => {},
  useConversationTurn: () => ({
    msgs: mockConv.msgs, busy: false, stopping: false, liveSessionId: '', loaded: mockConv.loaded,
    send: mockConv.send, replay: () => () => {}, stop: () => {}, setMsgs: () => {},
    loadFailed: mockConv.loadFailed, reload: mockConv.reload, answerFailed: mockConv.answerFailed,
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
jest.mock('@/lib/providers', () => ({ providerName: (id?: string) => id || '' }));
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
jest.mock('./AgentTurns', () => ({ AgentTurns: (p: { onCard?: string }) => <div className="turns" data-on-card={p.onCard || ''} />, harnessMark: () => ({ mark: null, motion: null }) }));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div className="pane">{children}{composer}</div>,
  AgentComposer: (p: { value: string; onChange: (v: string) => void; placeholder?: string }) => (
    <textarea aria-label="message" placeholder={p.placeholder} value={p.value} onChange={(e) => p.onChange(e.target.value)} />
  ),
}), { virtual: true });

import { rowOf } from '../setups';
import { Playground } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = { id: 'chrn_t', name: 'Support', base: 'hermes', defaultModel: 'gpt-5.4', systemPrompt: 'x', mcpServers: [], skills: [], createdAt: 1 } as unknown as CustomHarness;
const asked = (inputRequest: InputRequest): Msg[] => [
  { role: 'user', text: 'Set it up.' },
  { role: 'assistant', blocks: [], files: [], status: 'incomplete', incompleteReason: 'input_required', inputRequest },
];

let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
async function open() {
  await act(async () => {
    root.render(<Playground r={rowOf(H, 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}}
      slot={{ key: 'old', resume: 'hsess_old' }} />);
  });
  await flush();
}
const box = () => el.querySelector('textarea[aria-label="message"]') as HTMLTextAreaElement | null;
const button = (t: string) => Array.from(el.querySelectorAll('button')).find((b) => b.textContent === t || b.getAttribute('aria-label') === t) as HTMLButtonElement | undefined;

beforeEach(() => {
  sessionStorage.clear();
  mockConv.send.mockClear();
  mockConv.answerFailed = null;
  el = document.createElement('div');
  el.id = 'hrui';
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a question waiting: the card above the box, and the box says a reply of your own works too', async () => {
  mockConv.msgs = asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?' });
  await open();
  expect(el.querySelector('.input-request')).not.toBeNull();
  expect(box()?.placeholder).toBe('Or reply directly…');
});

test('a form is answered as one input_response with its answers, the thread showing the summary', async () => {
  mockConv.msgs = asked({ id: 'inreq_f', kind: 'form', prompt: 'Two things', questions: [
    { id: 'q1', kind: 'confirm', header: 'Go', prompt: 'Start now?' },
    { id: 'q2', kind: 'free_text', header: 'Day', prompt: 'Which day?' },
  ] });
  await open();
  const yes = Array.from(el.querySelectorAll('[role="radio"]')).find((r) => r.textContent?.includes('Yes')) as HTMLButtonElement;
  await act(async () => { yes.click(); });
  await act(async () => { button('Skip')!.click(); });
  expect(mockConv.send).toHaveBeenCalledWith('Go: Yes\nDay: Skipped', [],
    { input: [{ type: 'input_response', input_request_id: 'inreq_f', answers: { q1: 'yes', q2: null } }] });
});

test('a single question is answered with its answer', async () => {
  mockConv.msgs = asked({ id: 'inreq_c', kind: 'choice', prompt: 'Which?', options: [{ id: 'a', label: 'Apples' }, { id: 'b', label: 'Pears' }] });
  await open();
  const pears = Array.from(el.querySelectorAll('[role="radio"]')).find((r) => r.textContent?.includes('Pears')) as HTMLButtonElement;
  await act(async () => { pears.click(); });
  expect(mockConv.send).toHaveBeenCalledWith('Pears', [], { input: [{ type: 'input_response', input_request_id: 'inreq_c', answer: 'b' }] });
});

test('an expired question is not waiting: the box reads as it always does', async () => {
  mockConv.msgs = asked({ id: 'inreq_x', kind: 'free_text', prompt: 'Which day?', expires_at: 1 });
  await open();
  expect(el.querySelector('.input-request')?.textContent).toContain('expired');
  expect(box()?.placeholder).toBe('Follow up…');
});

test('the thread leaves the question to the card only while the card is asking it', async () => {
  const onCard = () => el.querySelector('.turns')?.getAttribute('data-on-card');
  mockConv.msgs = asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?' });
  await open();
  expect(onCard()).toBe('inreq_1');
  mockConv.msgs = asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?', expires_at: 1 });
  await open();
  expect(onCard()).toBe('');
});

test('a question that closed before the answer came is not waiting: the box reads as it always does', async () => {
  mockConv.msgs = asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?', closed: 'gone' });
  await open();
  expect(el.querySelector('.input-request')?.textContent).toContain('no longer open');
  expect(box()?.placeholder).toBe('Follow up…');
  expect(el.querySelector('.turns')?.getAttribute('data-on-card')).toBe('');
});

test('a question the task has gone on from has no card', async () => {
  mockConv.msgs = [...asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?' }), { role: 'user', text: 'Monday' },
    { role: 'assistant', blocks: [], files: [], status: 'done' }];
  await open();
  expect(el.querySelector('.input-request')).toBeNull();
});

test('an answer that did not go through: the card comes back with it, and says why', async () => {
  mockConv.msgs = asked({ id: 'inreq_1', kind: 'free_text', prompt: 'Which day?' });
  await open();
  const field = el.querySelector('.input-request textarea, .input-request input') as HTMLTextAreaElement;
  const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')?.set;
  await act(async () => { set?.call(field, 'Monday'); field.dispatchEvent(new Event('input', { bubbles: true })); });
  await act(async () => { button('Submit')!.click(); });
  // while it is on its way the card is gone, as the turn it started is the last one
  const waiting = mockConv.msgs;
  mockConv.msgs = [...waiting, { role: 'user', text: 'Monday' }, { role: 'assistant', blocks: [], files: [], status: 'running' }];
  await open();
  expect(el.querySelector('.input-request')).toBeNull();
  mockConv.msgs = waiting;
  mockConv.answerFailed = { id: 'inreq_1', message: 'Not sent. Check your connection and try again.', param: '' };
  await open();
  expect((el.querySelector('.input-request textarea, .input-request input') as HTMLTextAreaElement).value).toBe('Monday');
  expect(el.querySelector('.input-request [role="alert"]')?.textContent).toBe('Not sent. Check your connection and try again.');
});
