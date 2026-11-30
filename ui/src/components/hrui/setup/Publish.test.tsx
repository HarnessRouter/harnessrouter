/** @jest-environment jsdom */
// Publish on a setup's page: one row for each chat app it can answer in (Telegram, Slack, WhatsApp; no row without a
// server behind it), each with its state, each opening its own body beside the rail. The address names the open row
// (?ch=); none named, Telegram is the one beside the rail. Every figure is the server's (mocked here).
import { act, type ReactElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/tag', () => ({
  ...jest.requireActual('@/lib/tag'), listConnections: jest.fn(), getConnection: jest.fn(),
}));
jest.mock('../toast', () => ({ toast: jest.fn() }));

import { getConnection, listConnections, type Connection, type ConnectionDetail } from '@/lib/tag';
import type { SetupRow } from '../setups';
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

test('the rail: Telegram, Slack and WhatsApp, each with its state; no row without a server behind it', async () => {
  await draw(page(null));
  expect(rail()).toEqual([['Telegram', 'A Telegram bot', 'Not connected'], ['Slack', 'A Slack app', 'Not connected'],
    ['WhatsApp', 'A WhatsApp number', 'Not connected']]);
  expect(body()).not.toMatch(/Your app|Shop|Chat box/);
  expect(document.querySelector('.pb-note')).toBeNull();
  // none asked for: Telegram is the one beside the rail, and on a phone the rail shows (no .show-d)
  expect(document.querySelector('.pb-n.on b')?.textContent).toBe('Telegram');
  expect(document.querySelector('#pbMain h2')?.textContent).toBe('Telegram');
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
  expect(rail()).toEqual([['Telegram', '@acme_ops_bot', 'Connected'], ['Slack', 'Ops helper · Paused', 'Not connected'],
    ['WhatsApp', '+1 555-010-0001 · Needs attention', 'Not connected']]);
  expect(document.querySelector('.pb-note')?.textContent).toBe('1 connected');
  expect(document.querySelector('#pbMain .pb-hrow')?.textContent).toBe('Connected');
});

test('a slack app still being connected says so in its row', async () => {
  (listConnections as jest.Mock).mockResolvedValue([conn('slack', 'connecting', 'Ops helper')]);
  await draw(page(null));
  expect(rail()[1]).toEqual(['Slack', 'Connecting', 'Not connected']);
});

test('each row opens its own body', async () => {
  const onCh = jest.fn();
  await draw(page(null, onCh));
  for (const b of Array.from(document.querySelectorAll<HTMLButtonElement>('.pb-n'))) act(() => b.click());
  expect(onCh.mock.calls.map((c) => c[0])).toEqual(['telegram', 'slack', 'whatsapp']);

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

test('channelOf: ?ch= names one of the three rows, or none is open', () => {
  expect(channelOf('telegram')).toBe('telegram');
  expect(channelOf('slack')).toBe('slack');
  expect(channelOf('whatsapp')).toBe('whatsapp');
  // rows this console does not draw, and anything else, open none
  for (const x of ['app', 'shop', 'chat', 'Telegram', '', null]) expect(channelOf(x)).toBeNull();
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
  for (const ch of ['telegram', 'slack', 'whatsapp'] as const) {
    await draw(page(ch));
    expect(body()).not.toMatch(INTERNAL);
  }
});
