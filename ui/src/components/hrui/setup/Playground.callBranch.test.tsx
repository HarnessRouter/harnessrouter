/** @jest-environment jsdom */
// A call's reply ends as a typed reply does: the files it made are its file cards, and where its turn says a branch can
// be made from it (`branchable`, the server's own test), it has Branch, as a text reply has. Not while a call is on (the
// task's turns are still being kept, and opening the branch would leave the call). A branch of a voice task is made by
// its first call, which names the reply it branches from and goes on from what was said up to it.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness } from '@/lib/harness';
import type { AsstMsg, Msg } from '@/lib/conversation';
import type { SessionTurn } from '@/lib/chat';

const mockConv = { msgs: [] as Msg[], adopt: jest.fn() };
jest.mock('@/lib/conversation', () => ({
  ...jest.requireActual('@/lib/conversation'),
  useHarnessBus: () => {},
  useConversationTurn: () => ({
    msgs: mockConv.msgs, busy: false, stopping: false, liveSessionId: '', loadFailed: false, reload: jest.fn(),
    send: jest.fn(async () => true), stop: () => {}, setMsgs: () => {}, adopt: mockConv.adopt,
  }),
  callFeed: () => ({ fold: () => {}, end: () => {} }),
  readCallRecord: async () => null,
}));
const mockTurns = { turns: [] as SessionTurn[] };
jest.mock('@/lib/chat', () => ({
  ...jest.requireActual('@/lib/chat'),
  loadSessionTurns: async () => ({ turns: mockTurns.turns }), loadSessionOrigin: async () => ({}),
  fetchFileBlob: jest.fn(() => Promise.reject(new Error('no thumbs here'))),
}));
jest.mock('@/lib/harness', () => ({
  ...jest.requireActual('@/lib/harness'),
  useModelCatalogRead: () => ({ value: { hermes: { default: 'gpt-5.4', models: ['gpt-5.4'], unavailable: [] } }, failed: false, retry: jest.fn() }),
  modelAvailability: () => 'yes',
}));
jest.mock('./branch', () => ({ ...jest.requireActual('./branch'), sessionBranching: async () => true }));
jest.mock('@/lib/providers', () => ({ providerById: () => null, useModelProviders: () => ({ connectionFor: () => null }) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../Skel', () => ({ Skel: () => null, SkLine: () => null, SkThread: () => null }));
jest.mock('../start/prompts', () => ({ API_BASE: 'https://box.example/api/harness' }));
jest.mock('./TaskThread', () => ({ Md: () => null }));
// each reply: its file cards (the real ones), then its line with its actions
jest.mock('./AgentTurns', () => {
  const { FileCards } = jest.requireActual('./TurnFiles');
  return {
    AgentTurns: ({ msgs, actions }: { msgs: Msg[]; actions?: (t: number, m: AsstMsg) => React.ReactNode }) => (
      <div>{msgs.filter((m): m is AsstMsg => m.role === 'assistant').map((m, t) => (
        <div key={t} data-testid="reply"><FileCards files={m.files} onOpen={() => {}} />{actions?.(t, m)}</div>))}</div>),
    harnessMark: () => ({ mark: null, motion: null }),
  };
});
jest.mock('react-markdown', () => ({ __esModule: true, default: () => null }));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => null }));
jest.mock('rehype-sanitize', () => ({ __esModule: true, default: () => null }));
jest.mock('reifyui/agent-chat', () => ({
  ...jest.requireActual('reifyui/agent-chat'),
  FileCard: ({ name }: { name: string }) => <div className="uic-filecard">{name}</div>,
  ArtifactPanel: () => null,
  AgentConversation: ({ children, composer }: { children?: React.ReactNode; composer?: React.ReactNode }) => <div>{children}{composer}</div>,
  AgentComposer: () => <div className="composer"><textarea aria-label="message" /></div>,
}), { virtual: true });
jest.mock('../call/voiceCall', () => ({ ...jest.requireActual('../call/voiceCall'), useVoiceCalls: () => true }));
type HookOpts = { sid: () => string | null; branchFrom?: () => string; onPlaced: (s: string, m: string) => void };
const mockHook: { opts: HookOpts | null; phase: string } = { opts: null, phase: 'idle' };
jest.mock('../call/CallBar', () => {
  const actual = jest.requireActual('../call/CallBar');
  return { ...actual, useVoiceCall: (o: HookOpts) => { mockHook.opts = o; return { s: { phase: mockHook.phase }, start: jest.fn(), hangUp: jest.fn(), setMuted: jest.fn(), dismiss: jest.fn(), level: () => 0 }; } };
});

import { msgsFromTurns } from '@/lib/conversation';
import { rowOf } from '../setups';
import { Playground, type Slot } from './Playground';
import type { BranchDraft } from './branch';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const H = { id: 'chrn_v', name: 'Front desk', base: 'realtime', defaultModel: '', systemPrompt: '', mcpServers: [], skills: [], createdAt: 1 } as unknown as CustomHarness;
const SID = 'hsess_call';
// a call's turn as the task's record reads it once the call is over: what was said, the command it ran, the file it made
const CALL_TURN = {
  id: 'resp_said', status: 'completed', realtime: true, voice: 'marin', model: 'gpt-realtime-2.1', branchable: true,
  user: 'Please create a file called hello dot md that says hello world.', assistant: 'Done: hello.md says hello world.',
  tools: [{ name: 'run_command', arguments: '{"command": "printf hello > hello.md"}', output: '{"exit_code": 0}' }],
  files: [{ container_id: SID, file_id: 'cfile_1', filename: 'hello.md',
            download_url: `https://box.example/api/harness/v1/containers/${SID}/files/cfile_1/content` }],
} as unknown as SessionTurn;
let root: Root; let el: HTMLElement;
const branched = jest.fn();
const born = jest.fn();
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
async function open(slot: Partial<Slot>) {
  act(() => root.unmount());
  root = createRoot(el);                                            // each open is the task opened afresh
  await act(async () => {
    root.render(<Playground r={rowOf(H, 'Realtime Harness', [], false)} onRan={() => {}} onBorn={born} onPreview={() => {}}
      onBranch={branched} slot={{ key: 'k1', resume: null, ...slot }} />);
  });
  await flush();
}
const replies = () => Array.from(el.querySelectorAll('[data-testid="reply"]'));
const branchOf = (r: Element) => r.querySelector<HTMLButtonElement>('button[aria-label="Branch in a new task"]');
beforeEach(() => {
  mockTurns.turns = [CALL_TURN];
  mockConv.msgs = msgsFromTurns([CALL_TURN]).msgs;
  mockConv.adopt.mockClear(); branched.mockClear(); born.mockClear(); mockHook.opts = null; mockHook.phase = 'idle';
  el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a call’s reply shows the file it made as a card, and has Branch only where its turn says one can be made', async () => {
  await open({ key: SID, resume: SID });
  const [reply] = replies();
  expect(reply.querySelector('.pg-files')?.textContent).toContain('hello.md');
  expect(branchOf(reply)).not.toBeNull();
  await act(async () => { branchOf(reply)!.click(); });
  expect(branched).toHaveBeenCalledWith(expect.objectContaining({ from: SID, responseId: 'resp_said' }));
  // a reply its turn says cannot be branched has none, nor has any while a call is on
  mockTurns.turns = [{ ...CALL_TURN, branchable: false } as SessionTurn];
  await open({ key: SID, resume: SID });
  expect(branchOf(replies()[0])).toBeNull();
  mockTurns.turns = [CALL_TURN];
  mockHook.phase = 'live';
  await open({ key: SID, resume: SID });
  expect(branchOf(replies()[0])).toBeNull();
});

test('a branch of a voice task is made by its first call, which names the reply, and is a task like any other after', async () => {
  const draft: BranchDraft = { from: SID, title: 'Hello file', responseId: 'resp_said', msgs: mockConv.msgs, models: [''], model: '' };
  await open({ key: 'branch-1', resume: null, branch: draft });
  expect(mockHook.opts!.sid()).toBeNull();
  expect(mockHook.opts!.branchFrom!()).toBe('resp_said');
  await act(async () => { mockHook.opts!.onPlaced('hsess_branch', 'gpt-realtime-2.1'); });
  expect(mockConv.adopt).toHaveBeenCalledWith('hsess_branch');
  expect(born).toHaveBeenCalledWith('hsess_branch');
  expect(mockHook.opts!.sid()).toBe('hsess_branch');
  expect(mockHook.opts!.branchFrom!()).toBe('');                   // the next call goes on in the branch
});
