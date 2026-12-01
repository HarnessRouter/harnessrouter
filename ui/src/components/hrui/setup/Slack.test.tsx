/** @jest-environment jsdom */
// Publish › Slack: the three steps and where a waiting connection stopped,
// the page moving on by itself once Slack reaches the app, the connected app in Slack's words, and an app Slack
// stopped accepting taking new credentials. Every figure is the server's (mocked here).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/tag', () => ({
  ...jest.requireActual('@/lib/tag'), listConnections: jest.fn(), getConnection: jest.fn(), startSlack: jest.fn(),
  saveSlackCredentials: jest.fn(), resumeConnection: jest.fn(), disconnect: jest.fn(),
}));
jest.mock('../Skel', () => ({ Skel: ({ label }: { label: string }) => <div>{label}</div>, SkRows: () => null, SkLine: () => null }));
jest.mock('../toast', () => ({ toast: jest.fn() }));

import {
  disconnect, getConnection, listConnections, resumeConnection, saveSlackCredentials, startSlack, type ConnectionDetail,
} from '@/lib/tag';
import { ChannelPill, useConnections } from './Connection';
import { SlackBody } from './Slack';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; jest.useRealTimers(); jest.clearAllMocks(); });

const MANIFEST = { display_information: { name: 'Ops helper' } };
const SETTINGS = { dm_policy: 'pairing', group_policy: 'allowlist', member_edits: 'allow', history_limit: 50, ack_reaction: '👀' };
const CONN = { id: 'tacc_s1', channel: 'slack', bot_username: 'Ops helper', status: 'connecting', owner_member: 'member.o',
  harness_id: 'chrn_1', created_at: '1790000000', settings: SETTINGS };
const detail = (over: Partial<ConnectionDetail>) => ({
  ...CONN, live: { token_ok: true, reads_all_group_messages: true, delivery: null, waiting_updates: null, workspace_name: 'Acme' },
  pairing: [], people: [], groups: [], message_keep_days: 14, ...over,
});

function Body() {
  const t = useConnections('chrn_1');
  return <><span className="the-pill"><ChannelPill t={t} channel="slack" /></span><SlackBody harness="chrn_1" name="Ops helper" t={t} /></>;
}
const pill = () => document.querySelector('.the-pill')?.textContent;
async function open(list: unknown[]) {
  (listConnections as jest.Mock).mockResolvedValue(list);
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<Body />); });
  await flush();
}
const text = () => (document.body.textContent || '').replace(/\s+/g, ' ');
const steps = () => Array.from(document.querySelectorAll('ol.hx > li.hx-s')).map((li) => [li.querySelector('.hx-t b')?.textContent, li.className.replace('hx-s ', '')]);
const button = (label: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find((b) => b.textContent === label)!;
const type = (sel: string, value: string) => {
  const input = document.querySelector<HTMLInputElement>(sel)!;
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  act(() => { set.call(input, value); input.dispatchEvent(new Event('input', { bubbles: true })); });
};

test('not started: Prepare the app gets the manifest, and Open Slack carries it into Slack’s create page', async () => {
  await open([]);
  expect(steps()).toEqual([['Create the app', 'next'], ['Paste its bot token and signing secret', 'empty'], ['Let Slack reach it', 'empty']]);
  (startSlack as jest.Mock).mockResolvedValue({ ...CONN, manifest: MANIFEST });
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: false }));
  await act(async () => { button('Prepare the app').click(); });
  await flush();
  expect(startSlack).toHaveBeenCalledWith('chrn_1');
  const link = Array.from(document.querySelectorAll<HTMLAnchorElement>('a')).find((a) => a.textContent === 'Open Slack')!;
  expect(link.href.startsWith('https://api.slack.com/apps?new_app=1&manifest_json=')).toBe(true);
  expect(JSON.parse(decodeURIComponent(link.href.split('manifest_json=')[1]))).toEqual(MANIFEST);
  expect(steps().map((s) => s[1])).toEqual(['built', 'next', 'empty']);
});

test('a connection waiting for its credentials is picked up there; a wrong shape is said before anything is sent', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: false }));
  await open([CONN]);
  expect(steps().map((s) => s[1])).toEqual(['built', 'next', 'empty']);
  type('#sl-token-tacc_s1', '123456:not-slack');
  act(() => button('Save').click());
  expect(text()).toContain('Paste the Bot User OAuth Token. It starts with xoxb-.');
  expect(saveSlackCredentials).not.toHaveBeenCalled();

  type('#sl-token-tacc_s1', 'xoxb-1111111111-2222222222-AbCdEfGhIjKl');
  type('#sl-secret-tacc_s1', '8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e');
  (saveSlackCredentials as jest.Mock).mockResolvedValue(CONN);
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: true }));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(saveSlackCredentials).toHaveBeenCalledWith('tacc_s1', { bot_token: 'xoxb-1111111111-2222222222-AbCdEfGhIjKl', signing_secret: '8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e' });
  expect(steps().map((s) => s[1])).toEqual(['built', 'built', 'next']);
  expect(text()).toContain('Waiting for Slack');
});

test('once Slack reaches the app, the page moves on by itself to the connected app', async () => {
  jest.useFakeTimers();
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: true }));
  await open([CONN]);
  expect(text()).toContain('Waiting for Slack');
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active' }));
  await act(async () => { jest.advanceTimersByTime(5000); });
  await flush();
  expect(text()).toContain('Connected to Acme');
  expect(document.querySelector('ol.hx')).toBeNull();
});

test('the connected app speaks of channels and Slack member IDs, and reads every message of a channel it is in', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({
    status: 'active', groups: [{ kind: 'group', external_id: 'C0PUB00001', title: 'ops', state: 'allowed', username: '', expires_at: '',
      decided_at: '', left: false, waiting_first_message: false }],
  }));
  await open([{ ...CONN, status: 'active' }]);
  const t = text();
  expect(t).toContain('Channels');
  expect(t).toContain('#ops');
  expect(t).toContain('It reads every message in a channel you approve and keeps them for 14 days');
  expect(document.querySelector('label[for="cn-who"]')?.textContent).toBe('Member ID or email');
  expect(Array.from(document.querySelectorAll('option')).map((o) => o.textContent)).toContain('Channels you approve');
  expect(t).not.toMatch(/Telegram|privacy/i);
  expect(document.querySelector('a[href*="t.me"]')).toBeNull();
});

test('an app Slack stopped accepting takes new credentials here, then resumes', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'error', live: { token_ok: false, reads_all_group_messages: true, delivery: null, waiting_updates: null } }));
  await open([{ ...CONN, status: 'error' }]);
  expect(text()).toContain('Slack no longer accepts this app');
  type('#sl-token-tacc_s1', 'xoxb-1111111111-2222222222-AbCdEfGhIjKl');
  type('#sl-secret-tacc_s1', '8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e');
  (saveSlackCredentials as jest.Mock).mockResolvedValue(CONN);
  (resumeConnection as jest.Mock).mockResolvedValue({ ...CONN, status: 'active' });
  await act(async () => { button('Save').click(); });
  await flush();
  expect(saveSlackCredentials).toHaveBeenCalled();
  expect(resumeConnection).toHaveBeenCalledWith('tacc_s1');
});

test('Start over removes the waiting connection and begins again', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: false }));
  await open([CONN]);
  act(() => button('Start over').click());
  (disconnect as jest.Mock).mockResolvedValue({ ok: true });
  const confirm = document.querySelector<HTMLButtonElement>('.del-go')!;
  await act(async () => { confirm.click(); });
  await flush();
  expect(disconnect).toHaveBeenCalledWith('tacc_s1');
  expect(steps().map((s) => s[1])).toEqual(['next', 'empty', 'empty']);
});

// As WhatsApp's row: nothing reads a connection waiting for its credentials again on its own (the poll starts once
// they are saved), so a first read that failed must not leave "Loading" for good
test('a waiting app that could not be read says so, with Try again, not Loading for good', async () => {
  (getConnection as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  await open([CONN]);
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('This connection could not be read just now.');
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: false }));
  await act(async () => { button('Try again').click(); });
  await flush();
  expect(steps().map((s) => s[1])).toEqual(['built', 'next', 'empty']);
});

test('an app someone else is still connecting is theirs to finish: who, and no steps', async () => {
  await open([{ ...CONN, can_manage: false, owner_name: 'Sam Example' }]);
  expect(text()).toContain('A Slack app is being connected for it.');
  expect(text()).toContain('Being connected by Sam Example. Only they or an Admin can change it.');
  expect(steps()).toEqual([]);
  expect(document.querySelectorAll('button, input').length).toBe(0);
  expect(getConnection).not.toHaveBeenCalled();
});

test('Slack’s names are said before Open Slack only when they differ from the harness’s', async () => {
  const para = () => Array.from(document.querySelectorAll('p')).find((p) => p.textContent?.startsWith('Open Slack with'))!.textContent ?? '';
  await open([]);
  (startSlack as jest.Mock).mockResolvedValue({ ...CONN, manifest: MANIFEST });
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: false }));
  await act(async () => { button('Prepare the app').click(); });
  await flush();
  expect(para()).not.toContain('In Slack');                                   // the same name: nothing said
});

test('a renamed app and bot are both named before Open Slack', async () => {
  const renamed = { display_information: { name: '客服助手' }, features: { bot_user: { display_name: 'Harness' } } };
  const para = () => Array.from(document.querySelectorAll('p')).find((p) => p.textContent?.startsWith('Open Slack with'))!.textContent ?? '';
  await open([]);
  (startSlack as jest.Mock).mockResolvedValue({ ...CONN, manifest: renamed });
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: renamed, credentials_saved: false }));
  await act(async () => { button('Prepare the app').click(); });
  await flush();
  expect(para()).toContain('In Slack the app will be named 客服助手 and its bot Harness');
});

test('one new name for both is said once', async () => {
  const renamed = { display_information: { name: 'Docs helper for the team' }, features: { bot_user: { display_name: 'Docs helper for the team' } } };
  const para = () => Array.from(document.querySelectorAll('p')).find((p) => p.textContent?.startsWith('Open Slack with'))!.textContent ?? '';
  await open([]);
  (startSlack as jest.Mock).mockResolvedValue({ ...CONN, manifest: renamed });
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: renamed, credentials_saved: false }));
  await act(async () => { button('Prepare the app').click(); });
  await flush();
  expect(para()).toContain('In Slack it will be named Docs helper for the team, since');
  expect(para()).not.toContain('its bot');
});

// The pill reads the list, the body its own read of the connection: the pill follows that read, whatever changed it
// (else it says Connected after the app was removed, and Needs attention after Save)
test('the pill follows the connection as read: Slack stopped accepting it while the page was open', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'error', live: { token_ok: false, reads_all_group_messages: true, delivery: null, waiting_updates: null } }));
  await open([{ ...CONN, status: 'active' }]);
  expect(pill()).toBe('Needs attention');
});

test('the pill says Connected once new credentials are saved, with no reload', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'error', live: { token_ok: false, reads_all_group_messages: true, delivery: null, waiting_updates: null } }));
  await open([{ ...CONN, status: 'error' }]);
  expect(pill()).toBe('Needs attention');
  type('#sl-token-tacc_s1', 'xoxb-1111111111-2222222222-AbCdEfGhIjKl');
  type('#sl-secret-tacc_s1', '8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e');
  (saveSlackCredentials as jest.Mock).mockResolvedValue(CONN);
  (resumeConnection as jest.Mock).mockResolvedValue({ ...CONN, status: 'active' });
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active' }));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(pill()).toBe('Connected');
});

test('a refused Resume is read again: a removed app shows Needs attention and its two fields', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'paused' }));
  await open([{ ...CONN, status: 'paused' }]);
  expect(pill()).toBe('Paused');
  (resumeConnection as jest.Mock).mockRejectedValue(new Error("Slack no longer accepts this app's token"));
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'error', live: { token_ok: false, reads_all_group_messages: true, delivery: null, waiting_updates: null } }));
  await act(async () => { button('Resume').click(); });
  await flush();
  expect(pill()).toBe('Needs attention');
  expect(document.querySelector('#sl-token-tacc_s1')).not.toBeNull();
});

// The poll's read waits on Slack, so it can land after the read an action makes: drawn last, the older one would put
// the row and the pill back to the state before the action until the next poll, 20 s later
test('a slow read from before an action never overwrites the read after it: the row and the pill stay as the action left them', async () => {
  jest.useFakeTimers();
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'paused' }));
  await open([{ ...CONN, status: 'paused' }]);
  expect(pill()).toBe('Paused');
  let late: (v: unknown) => void = () => {};
  (getConnection as jest.Mock).mockImplementationOnce(() => new Promise((r) => { late = r; }));   // the poll's read, slow
  await act(async () => { jest.advanceTimersByTime(20000); });
  (resumeConnection as jest.Mock).mockResolvedValue({ ...CONN, status: 'active' });
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active' }));                     // the read after Resume
  await act(async () => { button('Resume').click(); });
  await flush();
  expect(pill()).toBe('Connected');
  await act(async () => { late(detail({ status: 'paused' })); });                                   // the poll's lands last
  await flush();
  expect(pill()).toBe('Connected');
  expect(button('Pause')).toBeDefined();
});

// A name over Slack's 35 characters for an app is cut, and nothing in it is refused: the note must not say the reason
// is characters Slack doesn't take
test('a name only cut for its length is not said to have characters Slack refuses', async () => {
  const long = 'Customer onboarding assistant for EMEA';                      // 38: the app name keeps 35, the bot all
  const cut = { display_information: { name: 'Customer onboarding assistant for E' }, features: { bot_user: { display_name: long } } };
  function Long() { const t = useConnections('chrn_1'); return <SlackBody harness="chrn_1" name={long} t={t} />; }
  (listConnections as jest.Mock).mockResolvedValue([CONN]);
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: cut, credentials_saved: false }));
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root.render(<Long />); });
  await flush();
  const para = Array.from(document.querySelectorAll('p')).find((p) => p.textContent?.startsWith('Open Slack with'))!.textContent ?? '';
  expect(para).toContain(`In Slack the app will be named Customer onboarding assistant for E and its bot ${long}`);
  expect(para).not.toContain('characters in names');
  expect(para).toContain('since Slack limits the characters and the length of names');
});

// Slack sends its events to the address the server put in the manifest (this server's own public one), never one
// written into the console: a box reached at its own address says that address, and nothing when the manifest has none
test('step 3 says where Slack sends its messages, from the manifest the server filled in', async () => {
  const hook = 'https://box.example.test/api/harness/v1/tag/hooks/slack/tacc_s1/events';
  const withHook = { ...MANIFEST, settings: { event_subscriptions: { request_url: hook } } };
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: withHook, credentials_saved: true }));
  await open([CONN]);
  const step3 = document.querySelectorAll('ol.hx > li.hx-s')[2].textContent || '';
  expect(step3).toContain(`Slack sends its messages to ${hook}`);
  act(() => root.unmount()); el.remove(); document.body.innerHTML = '';
  (getConnection as jest.Mock).mockResolvedValue(detail({ manifest: MANIFEST, credentials_saved: true }));
  await open([CONN]);
  expect(text()).not.toContain('Slack sends its messages to');
});
