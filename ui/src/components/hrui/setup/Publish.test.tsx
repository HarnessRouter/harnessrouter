/** @jest-environment jsdom */
// Publish on a setup's page: Your app first (the API: the Connect your app sheet's own steps, inline), then one row
// for each chat app it can answer in (Telegram, Slack, WhatsApp), each opening its own body beside the rail. No row
// without a server behind it (no Shop: this console has no listings), and no state claimed that nothing read says.
// The address names the open row (?ch=); none named, Your app is the one beside the rail. Every figure is the
// server's (mocked here).
import { act, type ReactElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/tag', () => ({
  ...jest.requireActual('@/lib/tag'), listConnections: jest.fn(), getConnection: jest.fn(),
}));
jest.mock('../toast', () => ({ toast: jest.fn() }));
// the key step reads the workspace's keys (none here)
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn(async () => ({ ok: true, status: 200, json: async () => ({ keys: [] }) })) }));
jest.mock('@/lib/analytics', () => ({ track: jest.fn() }));
jest.mock('@/lib/workspace', () => ({
  useWorkspace: jest.fn(() => ({ current: { id: 'ws.test', name: 'Test Workspace' }, defaultId: 'ws.test' })),
  workspaceHeaders: () => ({}), appendWorkspaceQuery: () => {},
}));

import { getConnection, listConnections, type Connection, type ConnectionDetail } from '@/lib/tag';
import type { SetupRow } from '../setups';
import { SetUpApp } from '../SetUpApp';
import { channelOf, PublishPage, type Channel } from './Publish';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const ROW = {
  h: { id: 'chrn_0123456789', name: 'Support replies', defaultModel: 'gpt-5.4', systemPrompt: 'Answer customer questions.' },
  baseName: 'Hermes', conn: 'none', tasksKnown: true,
} as unknown as SetupRow;
const SETTINGS = { dm_policy: 'pairing', group_policy: 'allowlist', member_edits: 'allow', history_limit: 50, ack_reaction: '👀' } as const;
const conn = (channel: Connection['channel'], status: Connection['status'], bot: string): Connection => ({
  id: `tacc_${channel}`, channel, bot_username: bot, status, owner_member: 'member.o', harness_id: 'chrn_0123456789',
  created_at: '1790000000', settings: { ...SETTINGS },
});

let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
const body = () => (document.body.textContent || '').replace(/\s+/g, ' ');
async function draw(node: ReactElement) { await act(async () => { root.render(node); }); await flush(); }
const page = (ch: Channel | null, onCh: (c: Channel | null) => void = () => {}) => <PublishPage r={ROW} ch={ch} onCh={onCh} />;
const titles = () => Array.from(document.querySelectorAll('#pbMain ol.hx > li.hx-s .hx-t b')).map((b) => b.textContent);
const rail = () => Array.from(document.querySelectorAll('.pb-n')).map((b) => [
  b.querySelector('b')?.textContent, b.querySelector('small')?.textContent, b.querySelector('.pb-bk')?.getAttribute('aria-label')]);

beforeEach(() => {
  (listConnections as jest.Mock).mockResolvedValue([]);
  el = document.createElement('div'); document.body.appendChild(el);
  root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; jest.clearAllMocks(); });

test('the rail: Your app (the API), then Telegram, Slack and WhatsApp, each chat with its state; no Shop', async () => {
  await draw(page(null));
  expect(rail()).toEqual([['Your app', 'API', null], ['Telegram', 'A Telegram bot', 'Not connected'], ['Slack', 'A Slack app', 'Not connected'],
    ['WhatsApp', 'A WhatsApp number', 'Not connected']]);
  expect(Array.from(document.querySelectorAll('.pb-n b')).map((b) => b.textContent)).not.toContain('Shop');
  expect(body()).not.toMatch(/Chat box/);
  expect(document.querySelector('.pb-note')).toBeNull();
  // none asked for: Your app is the one beside the rail, and on a phone the rail shows (no .show-d)
  expect(document.querySelector('.pb-n.on b')?.textContent).toBe('Your app');
  expect(document.querySelector('#pbMain h2')?.textContent).toBe('Your app');
  expect(document.querySelector('.pb-split')?.classList.contains('show-d')).toBe(false);
  expect(listConnections).toHaveBeenCalledTimes(1);                         // one read for the page, every row's
  expect(listConnections).toHaveBeenCalledWith('chrn_0123456789');
});

test('connected rows say the bot, app or number by name, and its state', async () => {
  (listConnections as jest.Mock).mockResolvedValue([
    conn('telegram', 'active', '@acme_ops_bot'), conn('slack', 'paused', 'Ops helper'), conn('whatsapp', 'error', '+1 555-010-0001')]);
  (getConnection as jest.Mock).mockImplementation(async () => ({
    ...conn('telegram', 'active', '@acme_ops_bot'), live: { token_ok: true, reads_all_group_messages: true, delivery: 'ok', waiting_updates: 0 },
    pairing: [], people: [], groups: [], message_keep_days: 14 } as ConnectionDetail));
  await draw(page(null));
  expect(rail()).toEqual([['Your app', 'API', null], ['Telegram', '@acme_ops_bot', 'Connected'], ['Slack', 'Ops helper · Paused', 'Not connected'],
    ['WhatsApp', '+1 555-010-0001 · Needs attention', 'Not connected']]);
  expect(document.querySelector('.pb-note')?.textContent).toBe('1 connected');
  await draw(page('telegram'));
  expect(document.querySelector('#pbMain .pb-hrow')?.textContent).toBe('Connected');
});

test('a slack app still being connected says so in its row', async () => {
  (listConnections as jest.Mock).mockResolvedValue([conn('slack', 'connecting', 'Ops helper')]);
  await draw(page(null));
  expect(rail()[2]).toEqual(['Slack', 'Connecting', 'Not connected']);
});

test('each row opens its own body', async () => {
  const onCh = jest.fn();
  await draw(page(null, onCh));
  for (const b of Array.from(document.querySelectorAll<HTMLButtonElement>('.pb-n'))) act(() => b.click());
  expect(onCh.mock.calls.map((c) => c[0])).toEqual(['app', 'telegram', 'slack', 'whatsapp']);

  await draw(page('telegram'));
  expect(document.querySelector('#pbMain h2')?.textContent).toBe('Telegram');
  expect(titles()).toEqual(['Create a bot', 'Let it work in groups', 'Paste the bot token']);
  expect(body()).toContain('Stored encrypted. It is never shown again.');
  expect(document.querySelector('.pb-split')?.classList.contains('show-d')).toBe(true);

  await draw(page('slack'));
  expect(document.querySelector('#pbMain h2')?.textContent).toBe('Slack');
  expect(titles()).toEqual(['Create the app', 'Paste its bot token and signing secret', 'Let Slack reach it']);

  await draw(page('whatsapp'));
  expect(document.querySelector('#pbMain h2')?.textContent).toBe('WhatsApp');
  expect(titles()).toEqual(['Prepare in Meta', 'Say what it does for your team', 'Paste the credentials']);
  expect(body()).toContain('WhatsApp Business number');
});

// Your app draws the Connect your app sheet's own two steps (one implementation, SetUpApp's useConnectSteps), its
// prompt well under its own id; and it claims no state, since nothing this console reads says an app is connected
test('Your app draws the Connect your app sheet’s own steps, with no state claimed', async () => {
  await draw(page('app'));
  const inline = titles();
  expect(inline).toHaveLength(2);
  expect(document.getElementById('pbCopySrc')).not.toBeNull();
  expect(document.querySelector('#pbMain .pb-hrow')).toBeNull();
  expect(document.querySelector('#pbMain .pill')).toBeNull();
  expect(body()).toContain('Your coding agent adds Support replies to your app with an API key. This instance runs Hermes behind it');
  expect(body()).not.toMatch(/Cloud|sandbox|Live\b|Mark live/);
  // the sheet, drawn beside it: the same steps, its prompt well under its own id
  const el2 = document.createElement('div'); document.body.appendChild(el2);
  const root2 = createRoot(el2);
  await act(async () => { root2.render(<SetUpApp r={ROW} onClose={() => {}} />); });
  await flush();
  const sheet = Array.from(document.querySelectorAll('[role="dialog"] ol.hx > li.hx-s .hx-t b')).map((b) => b.textContent);
  expect(sheet).toEqual(inline);
  expect(document.getElementById('copySrc')).not.toBeNull();
  act(() => root2.unmount()); el2.remove();
});

test('the rail answers the arrow keys, as a vertical list of tabs', async () => {
  const onCh = jest.fn();
  await draw(page('slack', onCh));
  const on = document.querySelector<HTMLButtonElement>('.pb-n.on')!;
  expect(on.getAttribute('aria-selected')).toBe('true');
  act(() => { on.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })); });
  expect(onCh).toHaveBeenLastCalledWith('whatsapp');
  act(() => { on.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true })); });
  expect(onCh).toHaveBeenLastCalledWith('telegram');
});

test('the open row’s back returns to the rail', async () => {
  const onCh = jest.fn();
  await draw(page('whatsapp', onCh));
  act(() => document.querySelector<HTMLButtonElement>('.pb-back')!.click());
  expect(onCh).toHaveBeenCalledWith(null);
});

test('channelOf: ?ch= names one of the four rows, or none is open', () => {
  expect(channelOf('app')).toBe('app');
  expect(channelOf('telegram')).toBe('telegram');
  expect(channelOf('slack')).toBe('slack');
  expect(channelOf('whatsapp')).toBe('whatsapp');
  // rows this console does not draw, and anything else, open none
  for (const x of ['shop', 'chat', 'Telegram', '', null]) expect(channelOf(x)).toBeNull();
});

test('a list that could not be read says so in the open row, with Try again, and claims no state', async () => {
  (listConnections as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  await draw(page('telegram'));
  expect(document.querySelector('#pbMain [role="alert"]')?.textContent).toContain('Your connections could not be read just now.');
  expect(document.querySelector('#pbMain .pb-hrow')?.textContent).toBe('');           // no "Not connected" guessed
  (listConnections as jest.Mock).mockResolvedValue([]);
  const retry = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find((b) => b.textContent === 'Try again')!;
  await act(async () => { retry.click(); });
  await flush();
  expect(titles()).toEqual(['Create a bot', 'Let it work in groups', 'Paste the bot token']);
});

// This console's copy describes what a person sees and does, never how it is built.
test('no row says how it is built', async () => {
  const INTERNAL = /\b(gateway|runner|engine|graph|sandbox|vault|tenant|container|mount)\b/i;
  for (const ch of ['app', 'telegram', 'slack', 'whatsapp'] as const) {
    await draw(page(ch));
    expect(body()).not.toMatch(INTERNAL);
  }
});
