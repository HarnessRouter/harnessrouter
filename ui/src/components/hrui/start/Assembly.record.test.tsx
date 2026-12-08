/** @jest-environment jsdom */
// A new setup's save card shows what was saved, read again from the setup's record (the memories walkthrough, 11-09:
// the card kept the name and the plugins the build proposed after Settings changed them), and its memory as a part like
// the skills, inside the board: "Memory" over the engine's name, the tile opening Change, the four engines and None (the
// memories spec, C1).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { CustomHarness } from '@/lib/harness';
import { service } from '../memories/fixtures';
import { CAPS } from '../memories/fixtures';

jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/plugs', () => ({ listPlugs: jest.fn(async () => ({ plugs: [] })) }));
jest.mock('../toast', () => ({ toast: jest.fn() }));

import { harnessFetch } from '@/lib/hfetch';
import { rowOf } from '../setups';
import { Assembly, withRecord, type AssemblyState } from './Assembly';
import { readRecord } from './compose';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const CFG = { name: 'Personalized customer support', instructions: 'You serve customers.', exampleTask: 'Hi', base: 'hermes', baseName: 'Hermes', model: 'gpt-5.4',
  skills: [], plugins: [{ id: 'm365', name: 'Microsoft 365' }], connectionsNeeded: [{ id: 'insforge', name: 'InsForge' }] };
const SAVED: AssemblyState = { cfg: CFG, savedAt: 1, plugins: { m365: 'on' }, done: true };
const H = (o: Partial<CustomHarness> = {}) => ({ id: 'chrn_t', name: 'ux-walk-support', base: 'hermes', defaultModel: 'gpt-5.4', systemPrompt: 'You serve customers well.', mcpServers: [], skills: [], createdAt: 1, ...o }) as unknown as CustomHarness;

test('once saved, the card is the record: its name, instructions and model as they stand now', () => {
  const s = withRecord(SAVED, rowOf(H(), 'Hermes', [], false));
  expect(s.cfg.name).toBe('ux-walk-support');
  expect(s.cfg.instructions).toBe('You serve customers well.');
  expect(s.hid).toBe('chrn_t');
});

test('a plugin taken away in Settings leaves the card; while the save goes on nothing is taken away', () => {
  const row = { ...rowOf(H(), 'Hermes', [], false), binding: null, added: { plugins: [{ kind: 'plug' as const, key: 'plug:insforge', type: 'insforge', on: true as const }], skills: [], tools: [] } };
  const done = withRecord(SAVED, row);
  expect(done.cfg.plugins).toEqual([]);
  expect(done.cfg.connectionsNeeded.map((p) => p.name)).toEqual(['InsForge']);
  const saving = withRecord({ ...SAVED, done: false }, row);
  expect(saving.cfg.plugins.map((p) => p.name)).toEqual(['Microsoft 365']);
});

describe('the plugins on the card', () => {
  let root: Root; let el: HTMLElement;
  beforeEach(() => {
    el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el);
    (harnessFetch as jest.Mock).mockImplementation(service({ 'GET /v1/harnesses/chrn_t': { id: 'chrn_t', name: 'x' } }).fetcher);
  });
  afterEach(() => { act(() => root.unmount()); el.remove(); });
  const tiles = () => Array.from(el.querySelectorAll('.bs-g3 .bs-t')).map((t) => [t.querySelector('small')?.textContent, t.querySelector('b')?.textContent]);
  // a setup saved with a plugin package, two skills of its own and an MCP server (12-01: the card named the skills and
  // the tool, and no plugin, while the Agent stack beside it said "Plugin 1 added")
  const own = (name: string) => ({ id: name, name, enabled: true, files: [{ path: 'SKILL.md', content: 'x' }] });
  const DESK = H({ plugins: [{ name: 'deskclock', enabled: true }], skills: [own('desk-clock'), own('time-zones')],
    mcpServers: [{ id: 'm1', name: 'Echo check', url: 'https://mcp.example.test/echo', enabled: true }] } as Partial<CustomHarness>);

  test('once saved, the record’s plugins are a tile like the skills’ and the tools’: how many, then their names', async () => {
    const built: AssemblyState = { cfg: { ...CFG, plugins: [], connectionsNeeded: [] }, savedAt: 1, plugins: {}, done: true };
    await act(async () => { root.render(<Assembly s={withRecord(built, rowOf(DESK, 'Hermes', [], false))} />); });
    expect(tiles()).toEqual([['2 skills', 'desk-clock, time-zones'], ['1 tool', 'Echo check'], ['1 plugin', 'deskclock']]);
  });

  test('a workspace plugin the build attached is counted there by its name, one not connected yet is said on its own', async () => {
    const row = { ...rowOf(H({ mcpServers: [] }), 'Hermes', [], false), binding: { plugs: ['m365', 'insforge'] },
      added: { plugins: [{ kind: 'plug' as const, key: 'plug:m365', type: 'm365', on: true as const }, { kind: 'plug' as const, key: 'plug:insforge', type: 'insforge', on: true as const }], skills: [], tools: [] } };
    await act(async () => { root.render(<Assembly s={withRecord(SAVED, row)} />); });
    expect(tiles()).toEqual([['1 plugin', 'Microsoft 365'], ['Not connected', 'InsForge']]);
    // while the save goes on, each plugin is its own brick as its attach answers
    await act(async () => { root.render(<Assembly s={withRecord({ ...SAVED, done: false, plugins: { m365: 'now' } }, row)} />); });
    expect(tiles()).toEqual([['Plugin', 'Microsoft 365'], ['Plugin', 'InsForge']]);
  });
});

describe('the memory part', () => {
  let root: Root; let el: HTMLElement;
  const flush = async () => { for (let i = 0; i < 12; i++) await act(async () => { await Promise.resolve(); }); };
  beforeEach(() => { el = document.createElement('div'); el.id = 'hrui'; document.body.appendChild(el); root = createRoot(el); });
  afterEach(() => { act(() => root.unmount()); el.remove(); });
  const OWN = { id: 'hmem_a', name: 'ux-walk-support', engine: 'mem0', scope: 'per_user', reason: 'It serves people, so it keeps each person’s facts and preferences, separately per person.' };
  const card = () => el.querySelector('.bs-board .bs-g3 .am-card') as HTMLElement | null;
  const said = () => { const c = card(); return c ? [c.tagName, c.querySelector('small')?.textContent, c.querySelector('b')?.textContent, c.title] : null; };

  test('saved: a tile in the board, the engine read from the harness and why as its tooltip; the tile opens Change', async () => {
    let mem: unknown = OWN;
    const s = service({
      'GET /v1/harnesses/chrn_t': () => ({ id: 'chrn_t', memory: mem }),
      'PUT /v1/harnesses/chrn_t/memory': (c: { body: { memory?: unknown } }) => { mem = c.body?.memory === 'none' ? null : mem; return { id: 'chrn_t', memory: mem, memory_reason: 'Turned off here.' }; },
      'GET /v1/memories/providers': { data: [CAPS.mem0, CAPS.graphiti] },
      'GET /v1/harnesses/chrn_t/memories': { object: 'harness.memories', principal: 'member:chrn_t', default_memory_id: null, observe: false, data: [] },
    });
    (harnessFetch as jest.Mock).mockImplementation(s.fetcher);
    await act(async () => { root.render(<Assembly s={withRecord(SAVED, rowOf(H(), 'Hermes', [], false))} />); });
    await flush();
    expect(said()).toEqual(['BUTTON', 'Memory', 'Mem0', 'Memory: Mem0. It serves people, so it keeps each person’s facts and preferences, separately per person.']);
    expect(card()?.classList.contains('on')).toBe(true);
    expect(card()?.querySelector('.bs-c .f-memory')).not.toBeNull();       // memory's own yellow brick
    expect(el.textContent).not.toContain('It serves people');            // the reason is the tooltip, not text on the card
    expect(card()?.getAttribute('aria-expanded')).toBe('false');
    await act(async () => { card()!.click(); });
    expect(card()?.getAttribute('aria-expanded')).toBe('true');
    expect(Array.from(el.querySelectorAll('.am-pop .mm-mi b')).map((b) => b.textContent)).toEqual(['Mem0', 'Graphiti', 'Hindsight', 'ReMe', 'None']);
    await act(async () => { (Array.from(el.querySelectorAll('.am-pop .mm-mi')).find((b) => b.textContent?.startsWith('None')) as HTMLButtonElement).click(); });
    await flush();
    expect(s.sent('PUT', '/v1/harnesses/chrn_t/memory')[0].body).toEqual({ memory: 'none' });
    expect(said()).toEqual(['BUTTON', 'Memory', 'None', 'Memory: None. Turned off here.']);
    expect(card()?.classList.contains('wait')).toBe(true);              // no memory: the brick drawn empty, no check
    expect(card()?.querySelector('.bs-ok')).toBeNull();
  });

  test('a service before 0.40 says nothing of an agent’s memory, and the card draws no memory part', async () => {
    const s = service({ 'GET /v1/harnesses/chrn_t': { id: 'chrn_t', name: 'x' } });
    (harnessFetch as jest.Mock).mockImplementation(s.fetcher);
    await act(async () => { root.render(<Assembly s={withRecord(SAVED, rowOf(H(), 'Hermes', [], false))} />); });
    await flush();
    expect(card()).toBeNull();
  });

  test('the build’s record, as the service writes it while it saves, draws the proposed memory', async () => {
    const raw = { key: 'k-build-1', status: 'building', step: 'saving',
      config: { name: CFG.name, instructions: CFG.instructions, base: 'hermes', model: 'gpt-5.4', skills: [], plugins: [], connectionsNeeded: [],
        memoryHint: 'each customer’s plan', memory: { engine: 'graphiti', scope: 'shared', reason: 'It tracks people, things and how they relate over time.' } } };
    const rec = readRecord(raw, { base: 'auto', model: 'auto', baseName: '' });
    await act(async () => { root.render(<Assembly s={{ cfg: rec!.config!, savedAt: null, plugins: {}, done: false }} />); });
    expect(said()).toEqual(['DIV', 'Memory', 'Graphiti', 'Memory: Graphiti. It tracks people, things and how they relate over time.']);
    // none running: the service's reason, with no engine
    const none = readRecord({ ...raw, config: { ...raw.config, memory: { engine: null, scope: 'per_user', reason: 'No memory engine is running here; one command starts them: deploy/memories/up.sh' } } },
      { base: 'auto', model: 'auto', baseName: '' });
    await act(async () => { root.render(<Assembly s={{ cfg: none!.config!, savedAt: null, plugins: {}, done: false }} />); });
    expect(said()).toEqual(['DIV', 'Memory', 'None', 'Memory: None. No memory engine is running here; one command starts them: deploy/memories/up.sh']);
  });

  test('before the harness exists, the part is what the build proposes, with nothing to change yet', async () => {
    await act(async () => { root.render(<Assembly s={{ cfg: { ...CFG, memory: { memory: { ...OWN, engine: 'graphiti', scope: 'shared', reason: 'It tracks people, things and how they relate over time.' }, reason: '' } }, savedAt: null, plugins: {}, done: false }} />); });
    expect(said()).toEqual(['DIV', 'Memory', 'Graphiti', 'Memory: Graphiti. It tracks people, things and how they relate over time.']);
    expect(el.querySelector('.am-card button, button.am-card')).toBeNull();
  });
});
