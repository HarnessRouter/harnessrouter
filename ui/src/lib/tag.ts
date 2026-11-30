// Chat connections: a harness answering in Telegram, Slack or WhatsApp as its own bot, app or number. The
// gateway's /v1/tag routes decide who may do what; this file only calls them through the console's proxy
// (/api/harness, the same calls every other gateway read makes) and turns their refusals into words.
import { harnessFetch } from '@/lib/hfetch';
import { gwHeaders } from '@/lib/harness';

const BASE = '/api/harness';

export type DmPolicy = 'pairing' | 'allowlist' | 'open' | 'disabled';
export type GroupPolicy = 'allowlist' | 'open' | 'disabled';

export interface TagSettings {
  dm_policy: DmPolicy; group_policy: GroupPolicy; member_edits: string; history_limit: number;
  ack_reaction: string;
}

export interface Connection {
  id: string; channel: 'telegram' | 'slack' | 'whatsapp'; bot_username: string; status: 'connecting' | 'active' | 'paused' | 'error';
  owner_member: string; harness_id: string; settings: TagSettings; created_at: string;
  /** Whether you may change it: the person who connected it and Admins may; anyone else in the workspace sees it.
   *  A server that leaves it out refused anyone else the read outright. */
  can_manage?: boolean;
  owner_name?: string;   // who connected it, by name (or address); empty when it could not be read
}

/** Whether you may change it (true when the server doesn't say: it then refused anyone else outright). */
export const canManage = (c: Connection) => c.can_manage !== false;

export interface Peer {
  kind: 'user' | 'group'; external_id: string; title: string; state: 'pending' | 'allowed' | 'blocked';
  /** A person's Telegram username, without the @, when they have one. */
  username: string; expires_at: string; decided_at: string; left: boolean;
  /** Added ahead by @username (Telegram) or phone number (WhatsApp, `tel:+…`): their external_id is that until their
   *  first direct message. */
  waiting_first_message: boolean;
  /** WhatsApp: the person's number (`+…`) when they share it, else empty. */
  phone?: string;
}

export interface Live {
  token_ok?: boolean | null; reads_all_group_messages: boolean | null; delivery: 'ok' | 'failing' | null; waiting_updates: number | null;
  workspace_name?: string | null;   // Slack: the workspace the app is in
  number?: string | null;           // WhatsApp: the number as Meta shows it
  verified_name?: string | null;    // WhatsApp: the business name Meta approved for it
}

export interface ConnectionDetail extends Connection {
  live: Live; pairing: Peer[]; people: Peer[]; groups: Peer[];
  message_keep_days?: number;   // how long a chat's messages are kept, as the server says
  approvals_wait?: boolean | null;   // a tool that needs approval waits for a person here; null: unknown
  manifest?: Record<string, unknown>;   // Slack, while connecting: the app to create
  credentials_saved?: boolean;          // Slack and WhatsApp, while connecting: the credentials are in
  use_text?: string;                    // WhatsApp: what the harness does for the team, as stated when connecting
  attested_at?: string;                 // WhatsApp: when that was confirmed
  /** WhatsApp, while connecting: Meta wouldn't take the callback from the server, so it is pasted by hand. */
  callback?: WhatsAppCallback;
  /** WhatsApp: the last message to a person Meta refused, until one goes (`at` in epoch seconds; `code` Meta's, or "?"). */
  send_failed?: { at: string; code: string };
}

export interface WhatsAppCallback { url: string; verify_token: string }

export class TagError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

const UNREADABLE = 'This could not be read just now. Try again in a moment.';

function words(status: number, detail: string): string {
  if (detail) return detail;
  if (status === 403) return 'Only the person who connected it or an Admin can change this connection.';
  if (status === 404) return 'That connection no longer exists.';
  if (status === 429) return 'Too many tries. Wait a minute and try again.';
  return 'That could not be done just now. Try again in a moment.';
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await harnessFetch(`${BASE}${path}`, {
    method, cache: 'no-store', headers: gwHeaders(),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const d = await r.json().catch(() => null);
  if (r.ok) {
    if (!d || typeof d !== 'object') throw new TagError(UNREADABLE, r.status);
    return d as T;
  }
  throw new TagError(words(r.status, typeof d?.detail === 'string' ? d.detail : ''), r.status);
}

const e = encodeURIComponent;
const a = (id: string) => `/v1/tag/accounts/${e(id)}`;

export const listConnections = (harness: string) =>
  call<{ accounts: Connection[] }>('GET', `/v1/tag/harnesses/${e(harness)}/accounts`).then((d) => {
    if (!Array.isArray(d.accounts)) throw new TagError(UNREADABLE, 200);
    return d.accounts;
  });
export const connectTelegram = (harness: string, b: { token: string }) =>
  call<Connection>('POST', `/v1/tag/harnesses/${e(harness)}/telegram`, b);
export const getConnection = (id: string) => call<ConnectionDetail>('GET', a(id));
export const changeSettings = (id: string, patch: Partial<TagSettings>) => call<Connection>('PATCH', a(id), patch);
export const pauseConnection = (id: string) => call<Connection>('POST', `${a(id)}/pause`);
export const resumeConnection = (id: string) => call<Connection>('POST', `${a(id)}/resume`);
export const disconnect = (id: string) => call<{ ok: boolean }>('DELETE', a(id));
export const approveCode = (id: string, code: string) =>
  call<Peer>('POST', `${a(id)}/pairing`, { code: code.trim().toUpperCase() });
export const decidePeer = (id: string, b: { kind: Peer['kind']; external_id: string; state: 'allowed' | 'blocked'; title?: string }) =>
  call<Peer>('POST', `${a(id)}/peers`, b);

/** A Bot API token's shape: the bot's number, a colon, its secret. Checked here only to say so early. */
export const looksLikeToken = (t: string) => /^\d{5,16}:[A-Za-z0-9_-]{30,64}$/.test(t.trim());

// Slack: the person's own app, made from the manifest the server fills in (its name, scopes and the address
// Slack sends events to, which is this server's own).
export const startSlack = (harness: string) =>
  call<Connection & { manifest: Record<string, unknown> }>('POST', `/v1/tag/harnesses/${e(harness)}/slack`, {});
export const saveSlackCredentials = (id: string, b: { bot_token: string; signing_secret: string }) =>
  call<Connection>('POST', `${a(id)}/slack-credentials`, b);

/** Slack's create-an-app page with this manifest filled in (it asks for the workspace, then creates). */
export const slackAppLink = (manifest: Record<string, unknown>) =>
  `https://api.slack.com/apps?new_app=1&manifest_json=${encodeURIComponent(JSON.stringify(manifest))}`;

/** The shapes Slack gives, checked here only to say so early. */
export const looksLikeSlackToken = (t: string) => /^xoxb-[A-Za-z0-9-]{10,}$/.test(t.trim());
export const looksLikeSigningSecret = (t: string) => /^[0-9a-f]{20,64}$/i.test(t.trim());

// WhatsApp: the person's own Meta app and WhatsApp Business number.
export const startWhatsApp = (harness: string, b: { use_text: string; attested: boolean }) =>
  call<Connection & { hook_url: string }>('POST', `/v1/tag/harnesses/${e(harness)}/whatsapp`, b);
export const saveWhatsAppCredentials = (id: string, b: { token: string; phone_number_id: string; waba_id: string; app_secret: string }) =>
  call<Connection & { verified_name?: string; callback?: WhatsAppCallback }>('POST', `${a(id)}/whatsapp-credentials`, b);

/** The shapes Meta gives, checked here only to say so early, as the server checks them. */
export const looksLikeMetaToken = (t: string) => /^[\x21-\x7e]{20,}$/.test(t.trim());
export const looksLikeMetaId = (t: string) => /^[0-9]{1,30}$/.test(t.trim());
export const looksLikeAppSecret = (t: string) => /^[0-9a-f]{16,64}$/i.test(t.trim());
/** The stated use's length, as the server takes it. */
export const USE_MIN = 10;
export const USE_MAX = 200;
