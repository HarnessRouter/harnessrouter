/** @jest-environment jsdom */
// Publish › Telegram's claims about a connected bot are the server's, never guessed: what is kept from a group and
// for how long only when the bot's privacy mode is known, and the line about tools that wait for approval only when
// the server says they wait in this organization.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/tag', () => ({
  ...jest.requireActual('@/lib/tag'), listConnections: jest.fn(), getConnection: jest.fn(),
}));
jest.mock('../Skel', () => ({ Skel: ({ label }: { label: string }) => <div>{label}</div>, SkRows: () => null, SkLine: () => null }));

import { getConnection, listConnections, type ConnectionDetail } from '@/lib/tag';
import { useConnections } from './Connection';
import { TelegramBody } from './Telegram';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
function Body() {           // as Publish draws it
  const t = useConnections('chrn_1');
  return <TelegramBody harness="chrn_1" name="Ops helper" t={t} />;
}
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
afterEach(() => { act(() => root.unmount()); el.remove(); });

const CONN = {
  id: 'tacc_1', channel: 'telegram', bot_username: '@acme_ops_bot', status: 'active', owner_member: 'member.o',
  harness_id: 'chrn_1', created_at: '1790000000',
  settings: { dm_policy: 'pairing', group_policy: 'allowlist', member_edits: 'allow', history_limit: 50, ack_reaction: '👀' },
};

async function open(detail: Partial<ConnectionDetail>) {
  (listConnections as jest.Mock).mockResolvedValue([CONN]);
  (getConnection as jest.Mock).mockResolvedValue({
    ...CONN, live: { token_ok: true, reads_all_group_messages: false, delivery: 'ok', waiting_updates: 0 },
    pairing: [], people: [], groups: [], message_keep_days: 14, ...detail,
  });
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<Body />); });
  await flush();
  return el.textContent || '';
}
const live = (reads: boolean | null) => ({ token_ok: true, reads_all_group_messages: reads, delivery: 'ok' as const, waiting_updates: 0 });

test('with privacy mode off, it says it reads and keeps every message of an approved group, for the days the server gives', async () => {
  const text = await open({ live: live(true), message_keep_days: 14 } as Partial<ConnectionDetail>);
  expect(text).toContain('It reads every message in a group you approve and keeps them for 14 days');
});

test('with privacy mode on, it says it keeps the messages it receives', async () => {
  const text = await open({ live: live(false) } as Partial<ConnectionDetail>);
  expect(text).toContain('It keeps the messages it receives in a group for 14 days');
});

test('with privacy mode unknown, or no figure from the server, it says nothing about what is kept', async () => {
  expect(await open({ live: live(null) } as Partial<ConnectionDetail>)).not.toMatch(/keeps? (them|the messages)/);
  act(() => root.unmount()); el.remove();
  expect(await open({ message_keep_days: undefined })).not.toMatch(/keeps? (them|the messages)/);
});

test('the line about tools waiting for approval shows only when the server says they wait here', async () => {
  const LINE = 'a tool that needs someone’s approval waits for it';
  expect(await open({ approvals_wait: true })).toContain(LINE);
  for (const v of [false, null, undefined]) {
    act(() => root.unmount()); el.remove();
    expect(await open({ approvals_wait: v })).not.toContain(LINE);
  }
});

// One who may see a connection but not change it gets the same view, read-only, and is told whom to ask; a read the
// server refuses says why, with no Try again.
test('one who can only see it gets every list and setting, no control, and who connected it', async () => {
  const ana = { kind: 'user', external_id: '501', title: 'Ana', state: 'allowed', username: 'ana', expires_at: '', decided_at: '', left: false, waiting_first_message: false };
  const text = await open({ can_manage: false, owner_name: 'Sam Example', people: [ana] } as Partial<ConnectionDetail>);
  expect(text).toContain('Connected by Sam Example. Only they or an Admin can change it.');
  expect(text).toContain('Ana');
  expect(text).toContain('With an approved code');
  expect(text).toContain('No groups yet.');
  expect(el.querySelectorAll('button, input, select').length).toBe(0);
});

// One who may only see it must not be told a group is "Waiting for you": it waits for whoever may decide it.
test('a waiting group waits for you only where you can decide it', async () => {
  const g = { kind: 'group', external_id: '-100', title: 'Ops', state: 'pending', username: '', expires_at: '', decided_at: '', left: false, waiting_first_message: false };
  const seen = await open({ can_manage: false, owner_name: 'Sam Example', groups: [g] } as Partial<ConnectionDetail>);
  expect(seen).toContain('Waiting for approval');
  expect(seen).not.toContain('Waiting for you');
  act(() => root.unmount()); el.remove();
  const mine = await open({ can_manage: true, groups: [g] } as Partial<ConnectionDetail>);
  expect(mine).toContain('Waiting for you');
});

test('one who may change it gets the controls (also when the server does not say)', async () => {
  await open({ can_manage: true });
  expect(el.querySelector('select#cn-dm')).not.toBeNull();
  expect(el.textContent).not.toContain('Only they or an Admin');
});

test('a list the server refuses says its words, not Try again', async () => {
  const { TagError } = jest.requireActual('@/lib/tag');
  (listConnections as jest.Mock).mockRejectedValue(new TagError('Only people in this harness’s workspace can see its chat connections.', 403));
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<Body />); });
  await flush();
  expect(el.textContent).toBe('Only people in this harness’s workspace can see its chat connections.');
});
