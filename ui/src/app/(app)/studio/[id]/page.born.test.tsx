/** @jest-environment jsdom */
// A new task gets its id a moment after its first message. The page then keeps it in the address and as the open task,
// when the person is still in it: gone on to another task, a new one, another tab or another page, they stay there.
import { act, createContext } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { TraceCard } from '@/lib/revamp-data';

let search = '';
const replace = jest.fn((href: string) => { search = href.includes('?') ? href.slice(href.indexOf('?') + 1) : ''; });
jest.mock('next/navigation', () => ({
  useParams: () => ({ id: 'h1' }),
  useRouter: () => ({ replace, push: jest.fn() }),
  useSearchParams: () => new URLSearchParams(search),
}));
const card = (sid: string, at: number): TraceCard => ({ session_id: sid, title: sid, status: 'completed', finished_at: at } as TraceCard);
const CARDS = [card('t2', 2000), card('t1', 1000)];
const mockList = {
  all: CARDS, byId: new Map([...CARDS, card('born', 3000)].map((c) => [c.session_id, c])), ready: true, failed: false, stale: false,
  more: false, reading: false, paused: false, pending: [],
  older: () => {}, refresh: () => {}, callOver: () => {}, reconnect: () => {}, drop: () => {}, add: () => {},
};
const mockReload = jest.fn();
jest.mock('@/components/hrui/setups', () => ({
  fromApp: () => false, isTest: () => false,
  useSetup: () => ({
    row: { h: { id: 'h1', name: 'My harness', source: '', createdAt: 1 }, binding: null },
    cards: [], missing: false, failed: false, reload: mockReload,
  }),
}));
jest.mock('@/components/hrui/setup/TaskRail', () => ({
  filterTasks: (l: { all: unknown[] }) => ({ shown: l.all }), NO_FILTER: {},
  useTaskList: () => mockList,
  useLinkedTask: () => ({ failed: false, retry: () => {} }),
  TaskList: ({ current, onOpen, onNew }: { current: string | null; onOpen: (sid: string) => void; onNew: () => void }) => (
    <div id="list" data-current={current ?? ''}>
      <button type="button" id="row-t1" onClick={() => onOpen('t1')}>t1</button>
      <button type="button" id="new" onClick={onNew}>New task</button>
    </div>
  ),
}));
jest.mock('@/components/hrui/setup/parts', () => ({
  useMedia: () => false,
  tabOf: (t: string | null) => (t === 'settings' ? 'settings' : 'tasks'),
  useSideOff: () => [false, () => {}],
  AgentHead: ({ onTab }: { onTab: (t: 'tasks' | 'settings') => void }) => (
    <header><button type="button" id="tab-tasks" onClick={() => onTab('tasks')}>Tasks</button>
      <button type="button" id="tab-settings" onClick={() => onTab('settings')}>Settings</button></header>
  ),
  StackPanel: () => null,
}));
jest.mock('@/components/hrui/setup/Publish', () => ({ channelOf: () => null, PublishPage: () => null }));
// the open conversation: what it is handed, as each render hands it
type Pg = { slot: { key: string; resume: string | null }; onBorn: (sid: string) => void; onCallOver: (sid: string) => void };
const mockPg: { now: Pg | null } = { now: null };
jest.mock('@/components/hrui/setup/Playground', () => ({ Playground: (p: Pg) => { mockPg.now = p; return null; } }));
jest.mock('@/components/hrui/setup/SetupSettings', () => ({ SetupSettings: () => <div id="settings" /> }));
jest.mock('@/components/hrui/setup/settingsModel', () => ({ hasSettingsDraft: () => false, layerOf: () => undefined, useBrickNav: () => {} }));
jest.mock('@/components/hrui/SetUpApp', () => ({ SetUpApp: () => null }));
jest.mock('@/components/hrui/Skel', () => ({ Skel: () => null, SkLine: () => null, SkRows: () => null, SkThread: () => null }));
jest.mock('@/components/hrui/setup/TaskDetail', () => ({
  TaskHead: ({ card: c }: { card: TraceCard }) => <h1 id="task-title">{c.session_id}</h1>,
  RecordedHead: () => null, NewTaskHead: () => null,
}));
jest.mock('@/components/hrui/setup/TurnFiles', () => ({ FilesPanel: () => null }));
jest.mock('@/components/hrui/setup/PreviewGrip', () => ({ PreviewGrip: () => null, usePreviewWidth: () => ({ width: 480 }) }));
jest.mock('@/components/hrui/setup/BrowserSlot', () => ({
  BrowserControl: () => null, BrowserSlot: () => null, browserStepsOf: () => [], stepOf: () => null,
  useTaskBrowser: () => ({ pane: { open: false }, live: undefined, step: null, show: () => {}, close: () => {} }),
}));
jest.mock('@/components/hrui/setup/AgentTurns', () => ({ TurnSteps: createContext(null) }));
jest.mock('@/lib/conversation', () => ({ getPaneState: () => ({ open: false }), setPaneState: () => {}, useConvState: () => ({ msgs: [] }) }));
jest.mock('@/components/hrui/start/check', () => ({ takeFirstTest: () => null }));
jest.mock('@/components/hrui/start/build', () => ({ useBuildOf: () => null }));
jest.mock('@/components/hrui/start/seed', () => ({ seededSetup: () => null }));
jest.mock('@/components/hrui/start/buildStack', () => ({ useBuildStack: () => ({ r: null, now: null, drops: null }) }));
jest.mock('@/components/hrui/start/replay', () => ({ useRecordedRunState: () => ({ run: null, failed: false, retry: () => {} }) }));
jest.mock('@/components/hrui/toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/workspace', () => ({
  useWorkspace: () => ({ current: { id: 'default', name: 'Default Workspace' }, setCurrent: () => {} }), workspaceElsewhere: () => null,
}));

import SetupPage from './page';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
const rerender = async () => { await act(async () => { root.render(<SetupPage />); }); };
const click = async (id: string) => { await act(async () => { (document.getElementById(id) as HTMLButtonElement).click(); }); await rerender(); };
/** what the page has as its open task: the bar's (its Trace, link and Stop are that task's), the list's, the address */
const shown = () => [document.getElementById('task-title')?.textContent ?? '', document.getElementById('list')?.dataset.current, new URLSearchParams(search).get('test') ?? ''];
/** a new task, its message sent: what its id is given to when it comes */
async function sent() {
  search = '';
  await rerender();
  await click('new');
  expect(shown()).toEqual(['', '', '']);
  const { onBorn } = mockPg.now!;
  replace.mockClear();
  return async (sid: string) => { await act(async () => { onBorn(sid); }); if (el.childElementCount) await rerender(); };
}

beforeEach(() => {
  window.matchMedia = (() => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} })) as unknown as typeof window.matchMedia;
  mockPg.now = null; el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('a call that is over: the harness is read again once its task no longer says running, and once only', async () => {
  const was = mockList.byId;
  const says = (status: string) => { mockList.byId = new Map([...CARDS, { ...card('call', 4000), status } as TraceCard].map((c) => [c.session_id, c])); };
  says('running');
  await rerender();
  mockReload.mockClear();
  await act(async () => { mockPg.now!.onCallOver('call'); });
  await rerender();
  expect(mockReload).not.toHaveBeenCalled();              // read now, it would still say running
  says('completed');
  await rerender(); await rerender();
  mockList.byId = was;
  expect(mockReload).toHaveBeenCalledTimes(1);
});
test('still in the new task: it is the open one, and in the address', async () => {
  const comes = await sent();
  await comes('born');
  expect(shown()).toEqual(['born', 'born', 'born']);
  expect(mockPg.now!.slot.resume).toBeNull();             // the conversation goes on as it is, not opened again
});
test('gone on to another task: that one stays open, in the bar, the list and the address', async () => {
  const comes = await sent();
  await click('row-t1');
  await comes('born');
  expect(shown()).toEqual(['t1', 't1', 't1']);
  expect(mockPg.now!.slot.key).toBe('t1');
});
test('gone on to another new task: it stays a new one', async () => {
  const comes = await sent();
  await new Promise((ok) => setTimeout(ok, 5));           // a new task is named by the moment it was opened
  await click('new');
  await comes('born');
  expect(shown()).toEqual(['', '', '']);
});
test('on Settings as it comes: Settings stays, and Tasks goes back to the new task', async () => {
  const comes = await sent();
  await click('tab-settings');
  await comes('born');
  expect(search).toBe('tab=settings');
  expect(document.getElementById('settings')).not.toBeNull();
  await click('tab-tasks');
  expect(shown()).toEqual(['born', 'born', 'born']);
});
test('the page was left: the address is not touched', async () => {
  const comes = await sent();
  act(() => root.unmount());
  await comes('born');
  expect(replace).not.toHaveBeenCalled();
  root = createRoot(el);
});
