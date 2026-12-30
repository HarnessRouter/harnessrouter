// The Shop's kit catalog reads (shop/kits). What this organization can run is read from the server or
// the read fails: never "nothing can run". A launched kit names what its setup really runs (the launch's
// own answer, or the catalog's), or nothing; never the suggestion in its place.
jest.mock('@/lib/chat', () => ({ authHeaders: () => ({}) }));
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/auth', () => ({ getSession: () => null }));
jest.mock('@/lib/workspace', () => ({ syncWorkspaceCookie: () => {} }));

import { harnessFetch } from '@/lib/hfetch';
import { appHref, envLine, envPending, fetchKitBases, hasApp, launchKit, refreshKit, runtimeOf, type Kit } from './kits';

const fetchMock = harnessFetch as jest.Mock;
const KIT = (over: Partial<Kit> = {}): Kit => ({
  id: 'dashboard', title: 'Dashboard', tagline: '', description: '', icon: '', accent: '', route: '/kits/dashboard', iconUrl: '',
  launched: false, harnessId: null, skills: [], runningOn: null,
  choices: [{ base: 'claude-code', model: 'opus', baseLabel: 'Claude Code', available: true, recommended: true }],
  ...over,
});

beforeEach(() => fetchMock.mockReset());

describe('fetchKitBases', () => {
  it('is the server’s list', async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ bases: [{ id: 'codex', label: 'Codex', models: [] }] }) });
    expect(await fetchKitBases()).toEqual([{ id: 'codex', label: 'Codex', models: [] }]);
  });
  it('throws when the read fails or answers no list', async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 503, json: async () => ({}) });
    await expect(fetchKitBases()).rejects.toThrow('503');
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
    await expect(fetchKitBases()).rejects.toThrow();
  });
});

describe('launchKit', () => {
  it('hands back what the harness runs on, from the launch’s own answer', async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ harnessId: 'h1', route: '/kits/dashboard', created: true, harness: { base: 'codex', defaultModel: 'gpt-b' } }) });
    expect(await launchKit('dashboard', { base: 'codex', model: 'gpt-b' })).toEqual({ harnessId: 'h1', route: '/kits/dashboard', created: true, runningOn: { base: 'codex', model: 'gpt-b' }, environment: null });
  });
  it('hands back what the kit’s environment is doing, from the same answer', async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ harnessId: 'h1', route: '', created: true, environment: { id: 'henv_1', status: 'building' } }) });
    expect((await launchKit('dashboard')).environment).toEqual({ id: 'henv_1', status: 'building' });
  });
  it('an answer without the harness names nothing it runs on', async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ harnessId: 'h1', route: '', created: false }) });
    expect((await launchKit('dashboard')).runningOn).toBeNull();
  });
});

describe('runtimeOf', () => {
  it('a kit not launched shows the pairing it suggests', () => {
    expect(runtimeOf(KIT())).toEqual({ base: 'claude-code', label: 'Claude Code', model: 'opus', suggested: true });
  });
  it('a launched kit shows what it runs on, else nothing; never the suggestion', () => {
    expect(runtimeOf(KIT({ launched: true, runningOn: { base: 'codex', model: 'gpt-b' } }), [{ id: 'codex', label: 'Codex', models: [] }]))
      .toEqual({ base: 'codex', label: 'Codex', model: 'gpt-b', suggested: false });
    expect(runtimeOf(KIT({ launched: true, runningOn: null }))).toBeNull();
  });
});

describe('envLine', () => {
  it('says nothing for a kit with no environment, one not launched, and one whose environment is ready', () => {
    expect(envLine(KIT({ launched: true }))).toBeNull();
    expect(envLine(KIT({ launched: false, environment: { id: 'henv_1', status: 'building' } }))).toBeNull();
    expect(envLine(KIT({ launched: true, environment: { id: 'henv_1', status: 'ready' } }))).toBeNull();
  });
  it('says it is being prepared while the first build runs, and that setting up failed when it did', () => {
    expect(envLine(KIT({ launched: true, environment: { id: 'henv_1', status: 'building' } }))).toEqual({ text: 'Preparing what this agent needs.', failed: false });
    expect(envLine(KIT({ launched: true, environment: { id: 'henv_1', status: 'empty' } }))?.failed).toBe(false);
    expect(envLine(KIT({ launched: true, environment: { id: 'henv_1', status: 'failed' } }))).toEqual({ text: 'Setting up failed.', failed: true });
  });
});

describe('envPending', () => {
  it('is true only for a launched kit whose environment is neither ready nor failed', () => {
    expect(envPending(KIT({ launched: true, environment: { id: 'henv_1', status: 'building' } }))).toBe(true);
    expect(envPending(KIT({ launched: true, environment: { id: 'henv_1', status: 'empty' } }))).toBe(true);
    expect(envPending(KIT({ launched: true, environment: { id: 'henv_1', status: 'ready' } }))).toBe(false);
    expect(envPending(KIT({ launched: true, environment: { id: 'henv_1', status: 'failed' } }))).toBe(false);
    expect(envPending(KIT({ launched: false, environment: { id: 'henv_1', status: 'building' } }))).toBe(false);
    expect(envPending(KIT({ launched: true }))).toBe(false);
    expect(envPending(null)).toBe(false);
  });
});

describe('hasApp', () => {
  it('is whether the kit names a route: one with none has no app to frame, whatever address one would have had', () => {
    expect(hasApp(KIT({ route: '/kits/dashboard' }))).toBe(true);
    expect(hasApp(KIT({ id: 'lovestory', route: '' }))).toBe(false);
    expect(appHref(KIT({ id: 'lovestory', route: '' }))).toBe('/kits/lovestory');   // why the route, not this, decides
  });
});

describe('refreshKit', () => {
  it('launches the kit again and returns at once; a launch that fails is not thrown', async () => {
    (harnessFetch as jest.Mock).mockResolvedValue({ ok: false, status: 503, json: async () => ({}) });
    expect(refreshKit('lovestory')).toBeUndefined();
    await new Promise((r) => setTimeout(r, 0));
    const calls = (harnessFetch as jest.Mock).mock.calls.filter(([u]) => String(u).endsWith('/kits/lovestory/launch'));
    expect(calls).toHaveLength(1);
    expect(calls[0][1].method).toBe('POST');
  });
});
