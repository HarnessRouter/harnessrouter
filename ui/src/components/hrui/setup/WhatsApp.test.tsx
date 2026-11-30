/** @jest-environment jsdom */
// Publish › WhatsApp: what to know before connecting, the use and the attestation both required, the credentials
// checked early for their shape, the callback to paste when Meta wouldn't take it from the server (the page moves on
// by itself once the first message arrives), and the connected number in WhatsApp's words: direct messages only,
// people by number, no "Anyone". Every figure is the server's (mocked here).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('@/lib/tag', () => ({
  ...jest.requireActual('@/lib/tag'), listConnections: jest.fn(), getConnection: jest.fn(), startWhatsApp: jest.fn(),
  saveWhatsAppCredentials: jest.fn(), resumeConnection: jest.fn(), disconnect: jest.fn(),
}));
jest.mock('../Skel', () => ({ Skel: ({ label }: { label: string }) => <div>{label}</div>, SkRows: () => null, SkLine: () => null }));
jest.mock('../toast', () => ({ toast: jest.fn() }));

import {
  disconnect, getConnection, listConnections, resumeConnection, saveWhatsAppCredentials, startWhatsApp, type ConnectionDetail, type Peer,
} from '@/lib/tag';
import { toast } from '../toast';
import { ChannelPill, useConnections } from './Connection';
import { WhatsAppBody } from './WhatsApp';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root;
let el: HTMLElement;
const flush = async () => { for (let i = 0; i < 8; i++) await act(async () => { await Promise.resolve(); }); };
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; jest.useRealTimers(); jest.clearAllMocks(); });

const SETTINGS = { dm_policy: 'pairing', group_policy: 'allowlist', member_edits: 'allow', history_limit: 50, ack_reaction: '👀' };
const CONN = { id: 'tacc_w1', channel: 'whatsapp', bot_username: '', status: 'connecting', owner_member: 'member.o',
  harness_id: 'chrn_1', created_at: '1790000000', settings: SETTINGS };
const LIVE = { token_ok: true, reads_all_group_messages: null, delivery: null, waiting_updates: null, number: '+1 555-010-0001', verified_name: 'Acme Stores' };
const USE = 'Daily store reports and stock lookups';
const detail = (over: Partial<ConnectionDetail>) => ({
  ...CONN, live: LIVE, pairing: [], people: [], groups: [], message_keep_days: 14, use_text: USE, attested_at: '1790000000', ...over,
});
const person = (over: Partial<Peer>): Peer => ({ kind: 'user', external_id: 'US.1', title: '', state: 'allowed', username: '',
  expires_at: '', decided_at: '', left: false, waiting_first_message: false, phone: '', ...over });
const CALLBACK = { url: 'https://example.test/v1/tag/hooks/whatsapp/tacc_w1', verify_token: 'vt-abc_123' };
const CREDS = { token: 'EAAtest0000000000000000000000000000000000', phone_number_id: '100000000000001', waba_id: '200000000000002',
  app_secret: '0123456789abcdef0123456789abcdef' };

function Body() {
  const t = useConnections('chrn_1');
  return <><span className="the-pill"><ChannelPill t={t} channel="whatsapp" /></span><WhatsAppBody harness="chrn_1" name="Store desk" t={t} /></>;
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
  const input = document.querySelector<HTMLInputElement | HTMLTextAreaElement>(sel)!;
  const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  act(() => { Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(input, value); input.dispatchEvent(new Event('input', { bubbles: true })); });
};
const fill = (c: Partial<typeof CREDS> = {}) => {
  const v = { ...CREDS, ...c };
  type('#wa-token-tacc_w1', v.token); type('#wa-pnid-tacc_w1', v.phone_number_id);
  type('#wa-waba-tacc_w1', v.waba_id); type('#wa-secret-tacc_w1', v.app_secret);
};

test('before connecting: one line and the three steps, no notes and no price figure', async () => {
  await open([]);
  const t = text();
  expect(t).not.toContain('What works on WhatsApp');                            // just the steps
  expect(t).not.toContain('Costs and Meta');
  expect(t).not.toMatch(/\$\s?\d|USD|€\s?\d/);                                  // Meta sets the prices: none written here
  expect(steps()).toEqual([['Prepare in Meta', 'next'], ['Say what it does for your team', 'next'], ['Paste the credentials', 'empty']]);
  const hrefs = Array.from(document.querySelectorAll<HTMLAnchorElement>('a')).map((a) => a.href);
  expect(hrefs.every((h) => /^https:\/\/(developers\.facebook\.com|www\.facebook\.com|www\.whatsapp\.com)\//.test(h))).toBe(true);
});

// Step 3 asks for four things "from step 1", so step 1 names every one of them, the App Secret too
test('step 1 names all four things step 3 asks for, the App Secret with where it is', async () => {
  await open([]);
  const step1 = document.querySelectorAll('ol.hx > li.hx-s')[0].textContent || '';
  expect(step1).toContain('App Secret');
  expect(step1).toContain('App settings › Basic');
});

test('the use and the attestation are both required before anything starts', async () => {
  await open([]);
  const go = () => button('Continue');
  expect(go().disabled).toBe(true);
  type('#wa-use', 'reports');                                                       // under ten characters
  act(() => document.querySelector<HTMLInputElement>('.wa-check input')!.click());
  expect(go().disabled).toBe(true);
  type('#wa-use', USE);
  expect(go().disabled).toBe(false);
  act(() => document.querySelector<HTMLInputElement>('.wa-check input')!.click()); // unticked again
  expect(go().disabled).toBe(true);
  expect(startWhatsApp).not.toHaveBeenCalled();
});

test('Continue starts the number with the use and the attestation, and the credentials come next', async () => {
  await open([]);
  type('#wa-use', `  ${USE}  `);
  act(() => document.querySelector<HTMLInputElement>('.wa-check input')!.click());
  (startWhatsApp as jest.Mock).mockResolvedValue({ ...CONN, hook_url: CALLBACK.url });
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await act(async () => { button('Continue').click(); });
  await flush();
  expect(startWhatsApp).toHaveBeenCalledWith('chrn_1', { use_text: USE, attested: true });
  expect(steps().map((s) => s[1])).toEqual(['built', 'built', 'next']);
  expect(text()).toContain(USE);
});

// A done step's summary is one line that never wraps, and the step list clips sideways: the stated use (up to 200
// characters) would be cut off there at every width
test('the stated use is said in step 2’s body, where it wraps, not in the one-line summary', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  const step2 = document.querySelectorAll('ol.hx > li.hx-s')[1];
  expect(step2.querySelector('.hx-sum')).toBeNull();
  expect(step2.querySelector('.hx-d')?.textContent).toBe(USE);
});

test('a refused start says the server’s words and starts nothing', async () => {
  await open([]);
  type('#wa-use', USE);
  act(() => document.querySelector<HTMLInputElement>('.wa-check input')!.click());
  const { TagError } = jest.requireActual('@/lib/tag');
  (startWhatsApp as jest.Mock).mockRejectedValue(new TagError('This harness already has a WhatsApp number (+1 555-010-0009).', 409));
  await act(async () => { button('Continue').click(); });
  await flush();
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('already has a WhatsApp number');
  expect(steps().map((s) => s[1])).toEqual(['next', 'next', 'empty']);
});

test.each([
  ['token', { token: 'short' }, 'Paste the system user’s token from step 1.'],
  ['phone number ID', { phone_number_id: '+1 555 010 0001' }, 'The phone number ID is a number.'],
  ['account ID', { waba_id: 'waba' }, 'The WhatsApp Business account ID is a number.'],
  ['App Secret', { app_secret: 'not-hex-at-all' }, 'Paste the App Secret'],
])('a %s of the wrong shape is said before anything is sent', async (_, bad, words) => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  fill(bad);
  act(() => button('Save').click());
  expect(text()).toContain(words);
  expect(saveWhatsAppCredentials).not.toHaveBeenCalled();
});

test('saved, and Meta took the callback: the number is connected, and the credentials are cleared from the page', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  fill();
  (saveWhatsAppCredentials as jest.Mock).mockResolvedValue({ ...CONN, status: 'active', bot_username: '+1 555-010-0001' });
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001' }));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(saveWhatsAppCredentials).toHaveBeenCalledWith('tacc_w1', CREDS);
  expect(toast).toHaveBeenCalledWith('+1 555-010-0001 is connected');
  expect(document.querySelector('ol.hx')).toBeNull();
  expect(pill()).toBe('Connected');
  expect(text()).not.toContain(CREDS.app_secret);
});

test('a refusal from Meta is said under the field it is about', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  fill();
  const { TagError } = jest.requireActual('@/lib/tag');
  (saveWhatsAppCredentials as jest.Mock).mockRejectedValue(new TagError('That phone number ID wasn’t found, or this token’s system user hasn’t been given the WhatsApp account (step 1).', 400));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(document.querySelector('#wa-pnid-tacc_w1')?.getAttribute('aria-invalid')).toBe('true');
});

test('when Meta wouldn’t take the callback, it is shown to paste, and the page moves on once a message arrives', async () => {
  jest.useFakeTimers();
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  fill();
  (saveWhatsAppCredentials as jest.Mock).mockResolvedValue({ ...CONN, callback: CALLBACK });
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: true, callback: CALLBACK }));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(steps().map((s) => s[0])).toEqual(['Prepare in Meta', 'Say what it does for your team', 'Paste the credentials', 'Paste the callback in Meta']);
  expect(text()).toContain(CALLBACK.url);
  expect(text()).toContain(CALLBACK.verify_token);
  expect(text()).toContain('messages to every number on this Meta app come here');
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001' }));
  await act(async () => { jest.advanceTimersByTime(5000); });
  await flush();
  expect(document.querySelector('ol.hx')).toBeNull();
  expect(text()).toContain('+1 555-010-0001 · Acme Stores');
});

test('the callback Meta wouldn’t take is shown from the save’s own answer, even if the read after it fails; the fields are emptied', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  fill();
  (saveWhatsAppCredentials as jest.Mock).mockResolvedValue({ ...CONN, callback: CALLBACK });
  (getConnection as jest.Mock).mockRejectedValue(new Error('offline'));
  await act(async () => { button('Save').click(); });
  await flush();
  expect(text()).toContain(CALLBACK.verify_token);
  expect(['token', 'pnid', 'waba', 'secret'].map((k) => document.querySelector<HTMLInputElement>(`#wa-${k}-tacc_w1`)?.value))
    .toEqual(['', '', '', '']);
});

// Nothing reads it again on its own until a callback is shown: a read that failed once left "Loading" for good
test('a waiting number that could not be read says so, with Try again, not Loading for good', async () => {
  (getConnection as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  await open([CONN]);
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('This connection could not be read just now.');
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await act(async () => { button('Try again').click(); });
  await flush();
  expect(steps().map((s) => s[1])).toEqual(['built', 'built', 'next']);
});

test('a number waiting for its pasted callback is picked up there after a reload', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: true, callback: CALLBACK }));
  await open([CONN]);
  expect(steps().map((s) => s[1])).toEqual(['built', 'built', 'built', 'next']);
  expect(text()).toContain('Waiting for the first message');
});

test('the connected number: Meta’s name for it, the stated use, how it works, and no groups at all', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001' }));
  await open([{ ...CONN, status: 'active', bot_username: '+1 555-010-0001' }]);
  const t = text();
  expect(t).toContain('+1 555-010-0001 · Acme Stores');
  expect(t).toContain(USE);
  expect(t).toContain('24-hour rule');
  expect(t).not.toContain('What works on WhatsApp');                              // the notes before connecting are done
  expect(t).not.toMatch(/Groups|group you approve/);
  const options = Array.from(document.querySelectorAll('option')).map((o) => o.textContent);
  expect(options).toEqual(['With an approved code', 'Only people already allowed', 'Nobody']);   // no "Anyone" on WhatsApp
  expect(document.querySelector('label[for="cn-who"]')?.textContent).toBe('Phone number');
  expect(t).not.toMatch(/Telegram|Slack/);
  expect(t).not.toContain('Meta refused');                                         // nothing refused: no Replies row
});

// Every reply can be refused while the row reads Connected. The server keeps the last refusal until one goes.
test('a message Meta refused is said under the number, with Meta’s code and when, until one goes', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001',
    send_failed: { at: '1790000000', code: '131030' } }));
  await open([{ ...CONN, status: 'active', bot_username: '+1 555-010-0001' }]);
  const t = text();
  expect(t).toContain('Meta refused the last message to someone (code 131030). People may not be getting answers.');
  expect(t).toContain(new Date(1790000000 * 1000).toLocaleString());
  expect(t).toContain('This clears once a message goes through.');
  const link = Array.from(document.querySelectorAll('a')).find((a) => a.textContent === 'What Meta’s codes mean');
  expect(link?.getAttribute('href')).toContain('error-codes');
  expect(t).toContain('+1 555-010-0001 · Acme Stores');                           // the number is still shown
});

test('a refusal without Meta’s code says no code', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001',
    send_failed: { at: '1790000000', code: '?' } }));
  await open([{ ...CONN, status: 'active', bot_username: '+1 555-010-0001' }]);
  expect(text()).toContain('Meta refused the last message to someone. People');
  expect(text()).not.toContain('code ?');
});

// The field's name is its label above it, short enough for a phone; the example is in its hint, never its placeholder
test('the field to add someone is labelled Phone number; the example is in its hint', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', bot_username: '+1 555-010-0001' }));
  await open([{ ...CONN, status: 'active', bot_username: '+1 555-010-0001' }]);
  const who = document.querySelector<HTMLInputElement>('.cn-who')!;
  expect(document.querySelector(`label[for="${who.id}"]`)?.textContent).toBe('Phone number');
  expect(who.placeholder).toBe('');
  expect(document.getElementById(who.getAttribute('aria-describedby')!)?.textContent).toContain('In international format, e.g. +1 555 010 0001.');
});

test('people are named by their number, or that they don’t share one', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'active', people: [
    person({ external_id: 'US.1', title: 'Ana', phone: '+15550100002' }),
    person({ external_id: 'US.2', title: 'Ben' }),
    person({ external_id: 'tel:+15550100003', waiting_first_message: true }),
  ] }));
  await open([{ ...CONN, status: 'active' }]);
  const rows = Array.from(document.querySelectorAll('.rcv-n')).map((r) => r.textContent);
  expect(rows).toEqual(['Ana+15550100002', 'BenNo phone number shared', '+15550100003Waiting for their first message']);
});

test('a number Meta stopped accepting takes new credentials here, then resumes', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ status: 'error', live: { ...LIVE, token_ok: false } }));
  await open([{ ...CONN, status: 'error' }]);
  expect(text()).toContain('Meta no longer accepts this number’s token');
  // no steps are on the page here, so nothing points at one: it says where a new token is made
  expect(document.querySelector('ol.hx')).toBeNull();
  expect(text()).not.toContain('step 1');
  expect(document.getElementById('wa-token-h-tacc_w1')?.textContent).toContain('Business settings › System users');
  fill({ token: 'short' });
  act(() => button('Save').click());
  expect(document.querySelector('[role="alert"]')?.textContent).toBe('Paste a new token for the system user (Business settings › System users › Generate token).');
  fill();
  (saveWhatsAppCredentials as jest.Mock).mockResolvedValue({ ...CONN, status: 'error' });
  (resumeConnection as jest.Mock).mockResolvedValue({ ...CONN, status: 'active' });
  await act(async () => { button('Save').click(); });
  await flush();
  expect(saveWhatsAppCredentials).toHaveBeenCalledWith('tacc_w1', CREDS);
  expect(resumeConnection).toHaveBeenCalledWith('tacc_w1');
});

test('Start over removes the waiting number and begins again', async () => {
  (getConnection as jest.Mock).mockResolvedValue(detail({ credentials_saved: false }));
  await open([CONN]);
  act(() => button('Start over').click());
  (disconnect as jest.Mock).mockResolvedValue({ ok: true });
  await act(async () => { document.querySelector<HTMLButtonElement>('.del-go')!.click(); });
  await flush();
  expect(disconnect).toHaveBeenCalledWith('tacc_w1');
  expect(steps().map((s) => s[1])).toEqual(['next', 'next', 'empty']);
});

test('a number someone else is still connecting is theirs to finish', async () => {
  await open([{ ...CONN, can_manage: false, owner_name: 'Sam Example' }]);
  expect(text()).toContain('A WhatsApp number is being connected for it.');
  expect(text()).toContain('Being connected by Sam Example.');
  expect(steps()).toEqual([]);
  expect(document.querySelectorAll('button, input, textarea').length).toBe(0);
});
