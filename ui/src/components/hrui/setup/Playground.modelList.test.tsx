/** @jest-environment jsdom */
// A model list only names the models: no default, no key, no price and no limit beside a name. What a choice cannot
// do here is said when it is chosen.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, ModelCatalog } from '@/lib/harness';

const mockConv = { send: jest.fn(async (_t: string, _f: unknown[]) => true), target: null as null | { model?: string }, loadFailed: false, reload: jest.fn() };
const mockThread = { msgs: [] as unknown[] };
jest.mock('@/lib/conversation', () => ({
  isInternalOutput: () => false,
  useHarnessBus: () => {},
  useConversationTurn: (o: { target: { model?: string } }) => {
    mockConv.target = o.target;
    return {
      msgs: mockThread.msgs, loaded: true, busy: false, stopping: false, liveSessionId: '',
      send: (t: string, f: unknown[]) => { mockConv.send(t, f); return Promise.resolve(true); },
      stop: () => {}, setMsgs: () => {}, loadFailed: mockConv.loadFailed, reload: mockConv.reload,
    };
  },
}));
jest.mock('@/lib/chat', () => ({ loadSessionTurns: jest.fn(async () => ({ turns: [] })) }));
const mockCat: { read: { value: ModelCatalog | null; failed: boolean; retry: jest.Mock } } = { read: { value: null, failed: false, retry: jest.fn() } };
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => mockCat.read,
  oobModels: () => (mockCat.read.value ? mockCat.read.value.hermes.models : []),
  modelRunsOn: (b: string, m: string) => (b === 'hermes' && ['glm-5.3', 'gpt-5.4'].includes(m) ? 'zai' : ''),
  oobDefaultModel: () => (mockCat.read.value ? mockCat.read.value.hermes.default : ''),
  modelAvailability: (_b: string, m: string) => (!mockCat.read.value ? 'unknown' : mockCat.read.value.hermes.unavailable.includes(m) ? 'no' : 'yes'),
}));
jest.mock('@/lib/providers', () => ({ providerName: (id?: string) => id || '' }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Skel', () => ({ Skel: () => null, SkLine: () => null, SkThread: () => null }));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
jest.mock('./AgentTurns', () => ({ AgentTurns: () => null, harnessMark: () => ({ mark: null, motion: null }) }));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div>{children}{composer}</div>,
  AgentComposer: (p: { value: string; onChange: (v: string) => void; onSend: () => void; sendDisabled?: boolean; onAttachFiles: (f: File[]) => void; left?: React.ReactNode }) => (
    <div className="composer">
      <textarea aria-label="message" value={p.value} onChange={(e) => p.onChange(e.target.value)} />
      <input aria-label="file" type="file" onChange={(e) => p.onAttachFiles(Array.from(e.target.files || []))} />
      <button type="button" className="run" disabled={p.sendDisabled} onClick={p.onSend}>Run task</button>
      {p.left}
    </div>
  ),
}), { virtual: true });

import { loadSessionTurns } from '@/lib/chat';
import { toast } from '../toast';
import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const CAT = (unavailable: string[] = []): ModelCatalog => ({ hermes: { default: 'gpt-5.4', models: ['gpt-5.4', 'glm-5.3', 'kimi-k3'], unavailable } });
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_t', name: 'Support', base: 'hermes', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;

let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
async function open(h: CustomHarness, slot: Partial<Slot> = {}) {
  await act(async () => {
    root.render(<Playground r={rowOf(h, 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}}
      slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
const pill = () => el.querySelector('.pg-opts .nw-pk') as HTMLButtonElement;


beforeEach(() => {
  mockCat.read = { value: CAT(), failed: false, retry: jest.fn() };
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

const rows = async () => {
  await act(async () => { pill().click(); });
  await flush();
  return Array.from(document.querySelectorAll('[role="option"]')) as HTMLButtonElement[];
};

test('the model menu names each model and nothing beside it: not the default, not the key it runs on', async () => {
  await open(H({ defaultModel: 'gpt-5.4' }));
  expect((await rows()).map((o) => o.textContent)).toEqual(['gpt-5.4', 'glm-5.3', 'kimi-k3']);
});

test('a model that cannot go on in this task is only named too; choosing it says why, and the choice stays', async () => {
  mockCat.read.value!.hermes.models = ['gpt-5.5', 'gpt-5.5-codex'];
  mockThread.msgs = [{ role: 'user', text: 'Hi' }, { role: 'assistant', blocks: [], files: [], status: 'done' }];
  (loadSessionTurns as jest.Mock).mockResolvedValue({ turns: [{ id: 'r1', status: 'completed', user: 'Hi', assistant: 'Hi', model: 'gpt-5.5' }] });
  await open(H({ base: 'codex', defaultModel: 'gpt-5.5' }), { resume: 'hsess_old' });
  const codex = (await rows()).find((o) => o.textContent === 'gpt-5.5-codex') as HTMLButtonElement;
  expect(codex.getAttribute('aria-disabled')).toBe('true');
  const was = pill().textContent;
  await act(async () => { codex.click(); });
  expect(toast).toHaveBeenCalledWith('Codex runs gpt-5.5-codex only in a task no other model has used. Start a new task for it.');
  expect(pill().textContent).toBe(was);
});
