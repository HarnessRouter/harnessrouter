/** @jest-environment jsdom */
// One kit's page. After a launch its header names what the launch says the setup runs on, the pairing
// the person chose, never the suggestion in its place; with no such answer it names nothing. What this
// organization can run, unread, is said in the launch sheet with Try again. A trace that cannot be read
// is said with Try again.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { Kit } from './kits';

jest.mock('next/link', () => ({ __esModule: true, default: ({ children, href, className }: { children: React.ReactNode; href: string; className?: string }) => <a className={className} href={href}>{children}</a> }));
const nav = { push: jest.fn(), replace: jest.fn() };
jest.mock('next/navigation', () => ({ useRouter: () => nav }));
jest.mock('@/lib/workspace', () => ({ useWorkspace: () => ({ current: { id: 'ws1', name: 'Default' }, loading: false }) }));
jest.mock('@/lib/harness', () => ({ getCustom: jest.fn(), testDatabase: jest.fn() }));
jest.mock('@/lib/revamp-data', () => ({ RUNNING: new Set(['running']), TERMINAL_OK: new Set(['completed']), TERMINAL_BAD: new Set(['failed']) }));
jest.mock('@/components/HarnessLogo', () => ({ harnessLogoSrc: () => '' }));
jest.mock('../Iso', () => ({ Iso: () => null }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('../setups', () => ({ rowOf: jest.fn() }));
jest.mock('../SetUpApp', () => ({ SetUpApp: () => null }));
jest.mock('../start/open', () => ({ openNewSetup: jest.fn() }));
jest.mock('../trace/TraceView', () => ({
  TraceView: ({ foot }: { foot?: React.ReactNode }) => <div className="trv-mock">{foot}</div>,
  dkind: () => 'tool', ROLE: { tool: 'Tool' },
  turnsOf: (rows: unknown[]) => (rows.length ? [rows] : []), turnSpan: () => ({ t0: null, t1: null }),
}));
jest.mock('./useKitRun', () => ({ useKitRun: jest.fn() }));
jest.mock('./kits', () => ({ ...jest.requireActual('./kits'), fetchKits: jest.fn(), fetchKitBases: jest.fn(), launchKit: jest.fn(), refreshKit: jest.fn() }));

import { fetchKitBases, fetchKits, launchKit, refreshKit } from './kits';
import { openNewSetup } from '../start/open';
import { useKitRun, type KitRun } from './useKitRun';
import { KitTryPage } from './KitTry';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const KIT: Kit = {
  id: 'dashboard', title: 'Dashboard', tagline: '', description: '', icon: '', accent: '', route: '/kits/dashboard', iconUrl: '',
  launched: false, harnessId: null, skills: [], runningOn: null,
  choices: [
    { base: 'claude-code', model: 'opus', baseLabel: 'Claude Code', available: true, recommended: true },
    { base: 'codex', model: 'gpt-b', baseLabel: 'Codex', available: true, recommended: false },
  ],
};
const BASES = [{ id: 'codex', label: 'Codex', models: [{ id: 'gpt-b', available: true }] }];
let run: KitRun;
let root: Root;
let el: HTMLElement;

const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
const meta = () => (document.querySelector('.kt-meta')?.textContent || '').replace(/\s+/g, ' ').trim();
async function click(label: string, scope: ParentNode = document) {
  const b = Array.from(scope.querySelectorAll('button')).find((x) => (x.textContent || '').trim() === label) as HTMLButtonElement | undefined;
  if (!b) throw new Error(`no button ${label}: ${document.body.textContent}`);
  await act(async () => { b.click(); await new Promise((r) => setTimeout(r, 0)); });
}
async function open() { await act(async () => { root.render(<KitTryPage kitId="dashboard" />); }); await flush(); }

beforeEach(() => {
  run = { card: null, st: null, rows: null, failed: false, retry: jest.fn() };
  (useKitRun as jest.Mock).mockImplementation(() => run);
  (fetchKits as jest.Mock).mockResolvedValue([KIT]);
  (openNewSetup as jest.Mock).mockReset(); (refreshKit as jest.Mock).mockReset(); nav.push.mockReset(); nav.replace.mockReset();
  (fetchKitBases as jest.Mock).mockReset().mockResolvedValue(BASES);
  (launchKit as jest.Mock).mockReset().mockResolvedValue({ harnessId: 'h1', route: '/kits/dashboard', created: true, runningOn: { base: 'codex', model: 'gpt-b' } });
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });

it('after a launch on another pairing, the header names that pairing, not the suggestion', async () => {
  await open();
  expect(meta()).toBe('Claude Codeopus');                        // not set up: the suggestion
  await click('Try it', document.querySelector('.kt-app')!);
  await click('Choose a different one');
  await click('Try it', document.querySelector('[role="dialog"]')!);
  expect(launchKit).toHaveBeenCalledWith('dashboard', expect.objectContaining({ base: 'codex', model: 'gpt-b' }));
  expect(meta()).toBe('Codexgpt-b');
});

it('a launch whose answer names no pairing leaves the header naming none', async () => {
  (launchKit as jest.Mock).mockResolvedValue({ harnessId: 'h1', route: '/kits/dashboard', created: true, runningOn: null });
  await open();
  await click('Try it', document.querySelector('.kt-app')!);
  await click('Try it', document.querySelector('[role="dialog"]')!);
  expect(meta()).toBe('');
});

it('what can run, unread: the launch sheet says so with Try again, which reads it again', async () => {
  (fetchKitBases as jest.Mock).mockReset().mockRejectedValueOnce(new Error('503')).mockResolvedValue(BASES);
  await open();
  await click('Try it', document.querySelector('.kt-app')!);
  await click('Choose a different one');
  expect(document.querySelector('[role="dialog"] [role="alert"]')?.textContent).toContain('could not be read just now');
  expect(document.body.textContent).not.toContain('Nothing you have connected');
  await click('Try again', document.querySelector('[role="dialog"]')!);
  await flush();
  expect(fetchKitBases).toHaveBeenCalledTimes(2);
  expect(document.querySelector('[role="dialog"] [role="alert"]')).toBeNull();
  expect((document.getElementById('klBase') as HTMLSelectElement).value).toBe('codex');
});

it('a trace that could not be read says so with Try again', async () => {
  run = { ...run, card: { session_id: 's1', status: 'completed', created_at: 1 } as KitRun['card'], st: 'done', failed: true };
  await open();
  const line = document.querySelector('.kt-pb [role="alert"]');
  expect(line?.textContent).toBe('The trace could not be read just now. Try again');
  await click('Try again', document.querySelector('.kt-pb')!);
  expect(run.retry).toHaveBeenCalledTimes(1);
  // rows on screen and a later read failing: the rows stay, and the line says they may be behind
  run = { ...run, rows: [{ i: 0, kind: 'tool', label: 'search' }] as KitRun['rows'] };
  await open();
  expect(document.querySelector('.trv-mock [role="alert"]')?.textContent).toBe('The trace could not be read just now. Try again');
});

it('names no plan, no price and no paused feed: the trace is whole on this instance', async () => {
  run = { ...run, card: { session_id: 's1', status: 'completed', created_at: 1 } as KitRun['card'], st: 'done', rows: [{ i: 0, kind: 'tool', label: 'search' }] as KitRun['rows'] };
  await open();
  expect(document.body.textContent).not.toMatch(/your plan|See plans|Live updates paused/i);
  expect(document.querySelector('a[href^="/billing"]')).toBeNull();
});

it('App and Trace are tabs that move with the arrow keys, only the open one in the Tab order', async () => {
  await open();
  const tabs = () => Array.from(document.querySelectorAll('.kt-tabs [role="tab"]')) as HTMLElement[];
  expect(tabs().map((t) => t.tabIndex)).toEqual([0, -1]);
  tabs()[0].focus();
  await act(async () => { tabs()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); });
  expect(document.querySelector('.kt-tabs [aria-selected="true"]')?.textContent).toBe('Trace');
  expect(document.querySelector('.kt')?.getAttribute('data-tab')).toBe('play');
  expect(document.activeElement?.textContent).toBe('Trace');
});

describe('the kit’s environment, on its own page', () => {
  const SET = (status?: string): Kit => ({ ...KIT, launched: true, harnessId: 'h1', runningOn: { base: 'codex', model: 'gpt-b' },
    ...(status ? { environment: { id: 'henv_1', status } } : {}) });
  const answer = (status?: string) => ({ harnessId: 'h1', route: '/kits/dashboard', created: false, runningOn: { base: 'codex', model: 'gpt-b' },
    environment: status ? { id: 'henv_1', status } : null });
  const tick = (ms: number) => act(async () => { jest.advanceTimersByTime(ms); for (let i = 0; i < 6; i++) await Promise.resolve(); });
  const line = () => (document.querySelector('p.kt-env')?.textContent || '').trim();
  const render = async () => { await act(async () => { root.render(<KitTryPage kitId="dashboard" />); }); await tick(0); };
  beforeEach(() => { jest.useFakeTimers(); });
  afterEach(() => { jest.useRealTimers(); });

  it('says it is being prepared while the build runs, and changes by itself when it ends', async () => {
    (fetchKits as jest.Mock).mockReset().mockResolvedValueOnce([SET('building')]).mockResolvedValueOnce([SET('building')]).mockResolvedValue([SET('ready')]);
    (launchKit as jest.Mock).mockResolvedValue(answer('building'));
    await render();
    expect(line()).toBe('Preparing what this agent needs.');
    expect(document.querySelector('p.kt-env')?.getAttribute('role')).toBe('status');
    await tick(5000);
    expect(line()).toBe('Preparing what this agent needs.');
    await tick(5000);
    expect(document.querySelector('p.kt-env')).toBeNull();
    const reads = (fetchKits as jest.Mock).mock.calls.length;
    await tick(20000);
    expect(fetchKits).toHaveBeenCalledTimes(reads);                 // the reading stops with the build
    expect(launchKit).toHaveBeenCalledTimes(1);                     // and reading it again never opens it again
  });

  it('says setting up failed, with where the reason is', async () => {
    (fetchKits as jest.Mock).mockReset().mockResolvedValue([SET('failed')]);
    (launchKit as jest.Mock).mockResolvedValue(answer('failed'));
    await render();
    expect(line()).toBe('Setting up failed. See why');
    expect(document.querySelector('p.kt-env.bad a')?.getAttribute('href')).toBe('/extensions?tab=envs');
  });

  it('takes what the launch’s own answer says: a kit opened whose environment that add started', async () => {
    (fetchKits as jest.Mock).mockReset().mockResolvedValueOnce([SET()]).mockResolvedValue([SET('building')]);
    (launchKit as jest.Mock).mockResolvedValue(answer('building'));
    await render();
    expect(line()).toBe('Preparing what this agent needs.');
  });

  it('says nothing for a kit with no environment or a ready one, and reads nothing again', async () => {
    (fetchKits as jest.Mock).mockReset().mockResolvedValue([SET('ready')]);
    (launchKit as jest.Mock).mockResolvedValue(answer('ready'));
    await render();
    expect(document.querySelector('p.kt-env')).toBeNull();
    await tick(30000);
    expect(fetchKits).toHaveBeenCalledTimes(1);
  });

  it('a kit just set up from this page shows it at once', async () => {
    (fetchKits as jest.Mock).mockReset().mockResolvedValue([KIT]);
    (launchKit as jest.Mock).mockResolvedValue({ ...answer('building'), created: true });
    await render();
    expect(document.querySelector('p.kt-env')).toBeNull();
    const b = Array.from(document.querySelector('.kt-app')!.querySelectorAll('button')).find((x) => (x.textContent || '').trim() === 'Try it')!;
    await act(async () => { b.click(); }); await tick(0);
    const go = Array.from(document.querySelector('[role="dialog"]')!.querySelectorAll('button')).find((x) => (x.textContent || '').trim() === 'Try it')!;
    await act(async () => { go.click(); }); await tick(0);
    expect(line()).toBe('Preparing what this agent needs.');
  });
});

// A kit with no app of its own (the Love Story kit, route ""): its page frames nothing and names no app address, so
// nothing on it can answer "Not found". It is what the kit is and one button. Not yet added, its launch sheet opens
// at once and Add opens its harness; added, its harness opens at once, in the page's place.
const LOVE: Kit = { ...KIT, id: 'lovestory', title: 'Love Story', tagline: 'Your photos, your story.', description: 'The agent films it.', route: '' };
async function openLove() { await act(async () => { root.render(<KitTryPage kitId="lovestory" />); }); await flush(); }

it('a kit with no app: no frame, no app address, no Launch to your users; Add sets it up and opens its harness', async () => {
  (fetchKits as jest.Mock).mockResolvedValue([LOVE]);
  (launchKit as jest.Mock).mockResolvedValue({ harnessId: 'h5', route: '', created: true, runningOn: null, environment: null });
  await openLove();
  expect(document.querySelector('iframe')).toBeNull();
  expect(document.querySelector('.kt-app, .kt-url, .kt-tabs')).toBeNull();
  expect(document.body.textContent).not.toContain('kits/lovestory');
  expect(document.body.textContent).not.toContain('Launch to your users');
  expect(document.querySelector('.kt-lead')?.textContent).toBe('Your photos, your story.');
  expect(document.querySelector('.kt-desc')?.textContent).toBe('The agent films it.');
  expect(launchKit).not.toHaveBeenCalled();
  expect(useKitRun).toHaveBeenLastCalledWith(null);
  expect(openNewSetup).not.toHaveBeenCalled();
  const d = document.querySelector('[role="dialog"]')!;
  expect(d.querySelector('h2, [id="klh"]')?.textContent).toBe('Add Love Story');
  await click('Add', d);
  expect(launchKit).toHaveBeenCalledWith('lovestory', expect.anything());
  expect(openNewSetup).toHaveBeenCalledWith(expect.anything(), { id: 'h5' });
});

it('a kit with no app, its sheet closed: the page stays, with Add, and still frames nothing', async () => {
  (fetchKits as jest.Mock).mockResolvedValue([LOVE]);
  await openLove();
  await click('Cancel', document.querySelector('[role="dialog"]')!);
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(document.querySelector('iframe')).toBeNull();
  expect(openNewSetup).not.toHaveBeenCalled();
  await click('Add', document.querySelector('.kt-act')!);
  expect(document.querySelector('[role="dialog"]')).not.toBeNull();
});

it('a kit with no app, added: its harness opens at once, in the page\u2019s place, and is brought current on the way without waiting', async () => {
  (fetchKits as jest.Mock).mockResolvedValue([{ ...LOVE, launched: true, harnessId: 'h9' }]);
  await openLove();
  expect(refreshKit).toHaveBeenCalledTimes(1);
  expect(refreshKit).toHaveBeenCalledWith('lovestory');
  expect(launchKit).not.toHaveBeenCalled();             // nothing is waited on: the refresh runs on its own
  expect(useKitRun).toHaveBeenLastCalledWith(null);
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(document.querySelector('iframe')).toBeNull();
  expect(openNewSetup).toHaveBeenCalledTimes(1);
  const [how, to] = (openNewSetup as jest.Mock).mock.calls[0];
  expect(to).toEqual({ id: 'h9' });
  // the page's place in the history: Back from the chat never lands on this page and is sent on again
  expect(how.push).toBe(nav.replace);
  // Open stays, for a person who comes back to it, and brings the kit current too
  await click('Open', document.querySelector('.kt-act')!);
  expect(openNewSetup).toHaveBeenLastCalledWith(expect.anything(), { id: 'h9' });
  expect(refreshKit).toHaveBeenCalledTimes(2);
});

it('a kit with no app, added, whose environment is being made: the page says so', async () => {
  (fetchKits as jest.Mock).mockResolvedValue([{ ...LOVE, launched: true, harnessId: 'h9', environment: { id: 'e1', status: 'building' } }]);
  await openLove();
  expect((document.querySelector('p.kt-env')?.textContent || '').trim()).toBe('Preparing what this agent needs.');
});

it('a kit with an app is framed as before and never sent to its harness on opening', async () => {
  (fetchKits as jest.Mock).mockResolvedValue([{ ...KIT, launched: true, harnessId: 'h1' }]);
  await open();
  expect(launchKit).toHaveBeenCalledWith('dashboard');
  expect(useKitRun).toHaveBeenLastCalledWith('h1');
  expect(document.querySelector('.kt-app')).not.toBeNull();
  expect(openNewSetup).not.toHaveBeenCalled();
  expect(refreshKit).not.toHaveBeenCalled();
});
