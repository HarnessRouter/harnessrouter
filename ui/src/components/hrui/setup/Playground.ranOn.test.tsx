/** @jest-environment jsdom */
// A turn that ran through another provider's key than the one the model list names says so, in its own quiet line.
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness, ModelCatalog } from '@/lib/harness';
import { service } from '../memories/fixtures';

const MSGS = [{ role: 'user', text: 'Hi, it is Dana. I prefer written steps.' }, { role: 'assistant', blocks: [], files: [], status: 'done' }];
const mockTarget: { backend: string | null } = { backend: null };
jest.mock('@/lib/conversation', () => ({
  isInternalOutput: () => false,
  useHarnessBus: () => {},
  useConversationTurn: (o: { target: { backend: string | null } }) => ({ ...(mockTarget.backend = o.target.backend, {}),
    msgs: MSGS, busy: false, stopping: false, liveSessionId: 'hsess_1',
    send: () => Promise.resolve(true), stop: () => {}, setMsgs: () => {}, loadFailed: false, reload: () => {},
  }),
}));
jest.mock('@/lib/chat', () => ({ loadSessionTurns: jest.fn(async () => ({ turns: [] })) }));
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
const mockListed = { provider: 'vercel' };
const CAT: ModelCatalog = { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } } as unknown as ModelCatalog;
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: CAT, failed: false, retry: jest.fn() }),
  oobModels: () => ['gpt-5.4'], oobDefaultModel: () => 'gpt-5.4', modelAvailability: () => 'yes',
  modelRunsOn: () => mockListed.provider,
}));
jest.mock('@/lib/providers', () => ({ providerName: (id?: string) => id || '' }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Skel', () => ({ Skel: () => null, SkLine: () => null, SkThread: () => null }));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
jest.mock('next/link', () => ({ __esModule: true, default: ({ children, href, className }: { children: ReactNode; href: string; className?: string }) => <a href={href} className={className}>{children}</a> }));
// every answer's own line, as the conversation draws it under the answer
jest.mock('./AgentTurns', () => ({
  AgentTurns: ({ msgs, actions }: { msgs: { role: string }[]; actions: (t: number, m: unknown) => ReactNode }) => (
    <div>{msgs.filter((m) => m.role === 'assistant').map((m, i) => <div key={i} className="turn-foot">{actions(i, m)}</div>)}</div>
  ),
  harnessMark: () => ({ mark: null, motion: null }),
}));
jest.mock('./TurnFiles', () => ({ FileCards: () => null, filesOf: () => [] }));
jest.mock('../start/build', () => ({ useBuildOf: () => null, noteFirstSid: jest.fn(), retryBuild: jest.fn() }));
jest.mock('reifyui/agent-chat', () => ({
  AgentConversation: ({ children, composer }: { children?: ReactNode; composer?: ReactNode }) => <div>{children}{composer}</div>,
  AgentComposer: () => <div className="composer" />,
}), { virtual: true });

import { harnessFetch } from '@/lib/hfetch';
import { loadSessionTurns } from '@/lib/chat';
import { rowOf } from '../setups';
import { Playground } from './Playground';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = { id: 'chrn_t', name: 'Support', base: 'hermes', defaultModel: 'gpt-5.4', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1 } as unknown as CustomHarness;
let root: Root; let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 12; i++) await act(async () => { await Promise.resolve(); }); };
beforeEach(() => { el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el); });
afterEach(() => { act(() => root.unmount()); el.remove(); });
async function open(turn: object, harness: object) {
  (loadSessionTurns as jest.Mock).mockResolvedValue({ turns: [{ id: 'resp_1', ...turn }] });
  (harnessFetch as jest.Mock).mockImplementation(service({ 'GET /v1/harnesses/chrn_t': { id: 'chrn_t', ...harness } }).fetcher);
  await act(async () => {
    root.render(<Playground r={rowOf(H, 'Hermes', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}} slot={{ key: 'k', resume: 'hsess_1' }} />);
  });
  await flush();
}
const line = () => el.querySelector('.turn-foot')?.textContent || '';

test('another key than the one listed is named on the turn', async () => {
  await open({ model: 'gpt-5.4', ran_on: { provider: 'openrouter' } }, {});
  expect(line()).toContain('Ran on your openrouter key');
});

test('the key listed, a turn that does not say, and a list that does not say: nothing is shown', async () => {
  await open({ model: 'gpt-5.4', ran_on: { provider: 'vercel' } }, {});
  expect(line()).not.toContain('Ran on');
  for (const ran_on of [undefined, null, {}]) {
    act(() => root.unmount()); root = createRoot(el);
    await open({ model: 'gpt-5.4', ran_on }, {});
    expect(line()).not.toContain('Ran on');
  }
  mockListed.provider = '';
  act(() => root.unmount()); root = createRoot(el);
  await open({ model: 'gpt-5.4', ran_on: { provider: 'openrouter' } }, {});
  expect(line()).not.toContain('Ran on');
});

test('a message on a setup whose base left the catalog still goes to the server, which says why it cannot run', async () => {
  // with no backend named, the conversation drops a message without a word (lib/conversation.ts send)
  const gone = { ...H, base: 'gonebase', baseLabel: 'Gone Base' } as CustomHarness;
  await act(async () => { root.render(<Playground r={rowOf(gone, 'Gone Base', [], false)} onRan={() => {}} onBorn={() => {}} onPreview={() => {}} slot={{ key: 'k', resume: null }} />); });
  await flush();
  expect(mockTarget.backend).toBe('gonebase');
});
