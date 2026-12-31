/** @jest-environment jsdom */
// The MCP page: the address is the one the console is open at, each client's command or config carries it, a key is made
// only by a click, and its secret is in the steps only while the page holds it.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('../toast', () => ({ toast: jest.fn() }));
const mockWs = { current: { id: 'ws1', name: 'Research' }, defaultId: 'ws1' };
jest.mock('@/lib/workspace', () => ({ useWorkspace: () => mockWs }));
jest.mock('../start/keys', () => ({ ...jest.requireActual('../start/keys'), useWsKeys: jest.fn() }));

import { useWsKeys } from '../start/keys';
import { McpPage } from './McpPage';
import { CLIENTS, addressAt, cursorConfig, reachOf } from './clients';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const SECRET = 'sk-hr-' + '0'.repeat(60) + '9f3c';
const URL_HERE = 'http://localhost/api/harness/v1/mcp';
let root: Root;
let el: HTMLElement;
let create: jest.Mock;
let retry: jest.Mock;
let writeText: jest.Mock;
let state: Record<string, unknown>;

const text = () => (el.textContent || '').replace(/\s+/g, ' ');
const button = (label: string) => Array.from(el.querySelectorAll('button')).find((b) => (b.getAttribute('aria-label') || b.textContent || '').trim() === label) || null;
async function click(label: string) {
  const b = button(label);
  if (!b) throw new Error(`no button ${label}: ${text()}`);
  await act(async () => { b.click(); await new Promise((r) => setTimeout(r, 0)); });
}
const wells = () => Array.from(el.querySelectorAll('.mp-code pre')).map((p) => p.textContent || '');
async function mount() {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<McpPage />); });
}

beforeEach(() => {
  mockWs.current = { id: 'ws1', name: 'Research' }; mockWs.defaultId = 'ws1';
  create = jest.fn(async () => ({ id: 'k2', secret: SECRET }));
  retry = jest.fn();
  state = { keys: [], live: null, error: false, retry, busy: false, create, nameProblem: () => '' };
  (useWsKeys as jest.Mock).mockImplementation(() => state);
  writeText = jest.fn(async () => undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
});
afterEach(() => { act(() => root.unmount()); el.remove(); });

test('the address is the console’s own, first on the page, and Copy copies it', async () => {
  await mount();
  expect(wells()[0]).toBe(URL_HERE);
  await click('Copy MCP address');
  expect(writeText).toHaveBeenCalledWith(URL_HERE);
});

test('every client has a tab, and its steps carry the address and a place for the key', async () => {
  await mount();
  expect(Array.from(el.querySelectorAll('[role="tab"]')).map((t) => t.textContent)).toEqual(['Claude Code', 'Codex', 'Grok Build (Cursor)', 'Other']);
  for (const c of CLIENTS) {
    await act(async () => { (el.querySelector(`#mp-t-${c}`) as HTMLButtonElement).click(); });
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.id).toBe(`mp-t-${c}`);
    const said = wells().slice(1).join('\n');
    expect(said).toContain(URL_HERE);
    expect(said).toContain('<your key>');
    expect(el.querySelectorAll('.mp-keybox')).toHaveLength(1);
  }
});

test('the commands and configs, word for word', async () => {
  await mount();
  expect(wells()[1]).toBe(`claude mcp add --transport http harnessrouter ${URL_HERE} --header "Authorization: Bearer <your key>" --scope user`);
  await click('Codex');
  expect(wells().slice(1)).toEqual(['export HARNESSROUTER_API_KEY="<your key>"',
    `[mcp_servers.harnessrouter]\nurl = "${URL_HERE}"\nbearer_token_env_var = "HARNESSROUTER_API_KEY"`]);
  expect(JSON.parse(cursorConfig(URL_HERE, 'k'))).toEqual({ mcpServers: { harnessrouter: { url: URL_HERE, headers: { Authorization: 'Bearer k' } } } });
  await click('Other');
  expect(wells().slice(1)).toEqual([URL_HERE, 'Authorization: Bearer <your key>']);
});

test('no key is made until Create key; then its secret fills every client’s steps, under a free name', async () => {
  state.keys = [{ id: 'k1', name: 'mcp' }];
  await mount();
  expect(create).not.toHaveBeenCalled();
  await click('Create key');
  expect(create).toHaveBeenCalledWith('mcp-2', 'mcp', expect.any(Function));
  expect(wells()[1]).toContain(`Bearer ${SECRET}`);
  expect(text()).toContain('Shown once.');
  expect(button('Create key')).toBeNull();
  await click('Copy key');
  expect(writeText).toHaveBeenCalledWith(SECRET);
  await click('Grok Build (Cursor)');
  expect(wells()[1]).toContain(`Bearer ${SECRET}`);
});

test('another workspace does not show the key made in the one before', async () => {
  await mount();
  await click('Create key');
  mockWs.current = { id: 'ws2', name: 'Support' };
  await act(async () => { root.render(<McpPage key="same" />); });
  expect(text()).not.toContain(SECRET);
});

test('the page says what a new key reaches', async () => {
  await mount();
  expect(text()).toContain('A new key reaches every workspace.');
  act(() => root.unmount()); el.remove();
  mockWs.current = { id: 'ws2', name: 'Support' };
  await mount();
  expect(text()).toContain('A new key reaches Support only.');
});

test('a refusal is said in the gateway’s words, and nothing is filled in', async () => {
  create.mockImplementation(async (_n: string, _s: string, refused: (w: string) => void) => { refused('Only an Admin can make a key.'); return null; });
  await mount();
  await click('Create key');
  expect(el.querySelector('[role="alert"]')?.textContent).toBe('Only an Admin can make a key.');
  expect(wells()[1]).toContain('<your key>');
});

test('keys that could not be read offer Try again, not Create key', async () => {
  state.keys = null; state.error = true;
  await mount();
  expect(button('Create key')).toBeNull();
  await click('Try again');
  expect(retry).toHaveBeenCalled();
});

test('what each kind of address needs said', () => {
  for (const o of ['http://localhost:3000', 'http://127.0.0.1:3000', 'http://[::1]:3000', 'https://localhost']) expect(reachOf(o)).toBe('local');
  for (const o of ['http://192.168.1.5:3000', 'http://hr.example.com']) expect(reachOf(o)).toBe('plain');
  expect(reachOf('https://hr.example.com')).toBe('ok');
  expect(addressAt('https://hr.example.com')).toBe('https://hr.example.com/api/harness/v1/mcp');
});
