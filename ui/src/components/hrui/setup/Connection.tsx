'use client';
// What every chat channel's row in Publish shares (setup/Telegram.tsx, setup/Slack.tsx, setup/WhatsApp.tsx): this
// setup's connections, read once for the page; the state pill; and a connected bot run the same way in each channel,
// in that channel's words: what the platform says about it now (the channel's own), the people who may message it,
// the groups or channels it works in, its settings, pause and disconnect. Every figure is the server's (lib/tag.ts).
// Anyone in the harness's workspace sees a connection; only the person who connected it and Admins change it, so for
// anyone else the same view is read-only and says whom to ask.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  approveCode, canManage, changeSettings, decidePeer, disconnect, getConnection, listConnections, pauseConnection,
  resumeConnection, TagError,
  type Connection, type ConnectionDetail, type DmPolicy, type GroupPolicy, type Peer,
} from '@/lib/tag';
import { ConfirmSheet } from '../Sheet';
import { Skel, SkLine, SkRows } from '../Skel';
import { toast } from '../toast';

const REFRESH_MS = 20000;
export const say = (e: unknown, fallback: string) => (e instanceof TagError && e.message ? e.message : fallback);
export const TRIED = 'That could not be done just now. Try again in a moment.';
/** A read the server refused (not yours to see, or gone): its words, and no Try again, which would only repeat it. */
const refusal = (e: unknown) => (e instanceof TagError && (e.status === 403 || e.status === 404) ? e.message : '');

export type ConnectionsState = ReturnType<typeof useConnections>;

/** This setup's connections, every channel's: null until read, `failed` when the read did not answer (never "none"). */
export function useConnections(harness: string) {
  const [list, setList] = useState<Connection[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [refused, setRefused] = useState('');
  const load = useCallback(async () => {
    try { setList(await listConnections(harness)); setFailed(false); setRefused(''); }
    catch (e) { setFailed(true); setRefused(refusal(e)); }
  }, [harness]);
  useEffect(() => { void load(); }, [load]);
  return {
    read: !!list, failed, refused, load,
    of: (channel: Connection['channel']) => list?.find((c) => c.channel === channel) || null,
    added: (c: Connection) => setList((l) => [...(l || []).filter((x) => x.id !== c.id), c]),
    gone: (id: string) => setList((l) => (l || []).filter((x) => x.id !== id)),
  };
}

/** The list's own states: refused (the server's words), could not be read (with Try again), or still reading. Null
 *  once it is read. */
export function ListState({ t }: { t: ConnectionsState }) {
  if (t.failed && !t.read && t.refused) return <p className="set-err" role="alert">{t.refused}</p>;
  if (t.failed && !t.read) {
    return <p className="set-err" role="alert">Your connections could not be read just now. <button type="button" className="link-q inl" onClick={() => void t.load()}>Try again</button></p>;
  }
  if (!t.read) return <Skel label="Loading"><SkRows n={3} lead={false} /></Skel>;
  return null;
}

export function StatePill({ c }: { c: Connection }) {
  if (c.status === 'active') return <span className="pill ok"><span className="dot ok" />Connected</span>;
  if (c.status === 'paused') return <span className="pill neutral">Paused</span>;
  if (c.status === 'error') return <span className="pill bad">Needs attention</span>;
  return <span className="pill run"><span className="dot run" />Connecting</span>;
}

/** A connection's pill (Not connected until one is read that says otherwise). */
export function ChannelPill({ t, channel }: { t: ConnectionsState; channel: Connection['channel'] }) {
  const c = t.of(channel);
  return c ? <StatePill c={c} /> : t.read ? <span className="pill neutral">Not connected</span> : null;
}

/** How a channel speaks of itself, its people and its groups. */
export interface Words {
  platform: string;                                        // "Telegram"
  group: string;                                           // "group" | "channel"
  groupWords: Record<GroupPolicy, string>;
  botLink?: (d: ConnectionDetail) => string;               // where the bot opens, when the platform has an address
  errorLine: string;                                       // the connection is in error
  noGroups: (d: ConnectionDetail) => string;               // the groups list is empty
  groupTitle: (p: Peer) => string;
  /** the field that adds someone ahead: its label (what to type), its length, and how to find it */
  person: { label: string; maxLength: number; hint: ReactNode };
  openDm: string;                                          // the confirm for "Anyone" may message it
  disconnectBody: (d: ConnectionDetail) => string;
  /** Who may message it, as offered here (WhatsApp leaves out "Anyone", as the server does); all of them when absent. */
  dmPolicies?: DmPolicy[];
  /** Direct messages only (WhatsApp): no groups list and no groups setting. */
  dmOnly?: boolean;
  /** A person's label and the line under it, when the channel names people its own way (WhatsApp: by number). */
  personNames?: (p: Peer) => [string, string];
}

type Act = (fn: () => Promise<unknown>, done?: string) => Promise<boolean>;
export type { Act };

/** A connected bot, run in its channel's words. `health` draws what the platform says about it now; `fix` what the
 *  owner can do about an error there (Slack: new credentials). */
export function Manage({ c, words, health, fix, onGone, onState }: {
  c: Connection; words: Words;
  health: (d: ConnectionDetail) => ReactNode;
  fix?: (d: ConnectionDetail, act: Act) => ReactNode;
  onGone: () => void;
  /** the state this connection was read in, for the list's pill (ChannelPill), which reads the list, not this */
  onState: (status: Connection['status']) => void;
}) {
  const [d, setD] = useState<ConnectionDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const [refused, setRefused] = useState('');
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState<null | 'disconnect' | { dm?: DmPolicy; group?: GroupPolicy }>(null);
  // Only the latest read is drawn: the poll's waits on the platform, so it can land after an action's newer one
  const reads = useRef(0);
  const load = useCallback(async () => {
    const n = ++reads.current;
    try { const got = await getConnection(c.id); if (n === reads.current) { setD(got); setFailed(false); setRefused(''); } }
    catch (e) { if (n === reads.current) { setFailed(true); setRefused(refusal(e)); } }
  }, [c.id]);
  useEffect(() => {
    void load();
    const t = window.setInterval(() => { if (document.visibilityState === 'visible') void load(); }, REFRESH_MS);
    return () => window.clearInterval(t);
  }, [load]);
  // The pill follows every read of this connection: an action's, and the poll's when Slack or Telegram changed it
  // (an app removed in Slack, then Resumed, then Saved: without this the pill kept the state before each)
  const status = d?.status;
  useEffect(() => { if (status && status !== c.status) onState(status); }, [status, c.status, onState]);

  /** True when it worked (a refusal is toasted in the server's words). A refused one is read again too: it can
   *  have changed the state (Slack's Resume of a removed app puts it in error, where its fields are). */
  const act: Act = async (fn, done) => {
    setBusy(true);
    try { await fn(); if (done) toast(done); await load(); return true; }
    catch (e) { toast(say(e, TRIED)); await load(); return false; }
    finally { setBusy(false); }
  };

  if (!d) {
    if (failed && refused) return <p className="set-err" role="alert">{refused}</p>;
    return failed
      ? <p className="set-err" role="alert">This connection could not be read just now. <button type="button" className="link-q inl" onClick={() => void load()}>Try again</button></p>
      : <Skel label="Loading"><SkLine h={14} w="40%" /><SkRows n={4} lead={false} /></Skel>;
  }
  const link = words.botLink?.(d);
  const G = words.group[0].toUpperCase() + words.group.slice(1);
  const can = canManage(d);

  return (
    <div className="cn-body">
      <div className="set-row cn-bot">
        <span className="set-v">{link ? <a className="link-q inl" href={link} target="_blank" rel="noreferrer">{d.bot_username}</a> : <b>{d.bot_username}</b>}</span>
        {!can ? null : d.status === 'paused' || d.status === 'error'
          ? <button type="button" className="btn small" disabled={busy} onClick={() => void act(() => resumeConnection(d.id), 'Resumed')}>Resume</button>
          : <button type="button" className="btn small" disabled={busy} onClick={() => void act(() => pauseConnection(d.id), 'Paused')}>Pause</button>}
      </div>
      {can ? null : <ViewOnly c={d} />}
      {d.status === 'error' && can ? <p className="set-hint bad">{words.errorLine}</p> : null}
      {can ? fix?.(d, act) : null}

      {health(d)}
      {/* Only when the server says so: in most organizations such a tool runs at once. */}
      {d.approvals_wait === true ? (
        <p className="set-hint">In this organization, a tool that needs someone&rsquo;s approval waits for it, and its result isn&rsquo;t posted back to the chat once approved. Ask again in the chat after it&rsquo;s approved.</p>
      ) : null}

      {can ? <People d={d} words={words} busy={busy} act={act} /> : <SeenPeople d={d} words={words} />}

      {words.dmOnly ? null : (
        <div className="set-mgr">
          <p className="set-sub">{G}s</p>
          {!d.groups.length ? (
            <p className="set-hint">{can ? words.noGroups(d) : `No ${words.group}s yet.`}</p>
          ) : d.groups.map((g) => <PeerRow key={g.external_id} p={g} words={words} busy={busy}
            onDecide={can ? (state) => void act(() => decidePeer(d.id, { kind: 'group', external_id: g.external_id, state })) : undefined} />)}
          <Kept d={d} group={words.group} />
        </div>
      )}

      {can ? (
        <Settings d={d} words={words} busy={busy} onChange={(patch) => void act(() => changeSettings(d.id, patch), 'Saved')}
          onAskOpen={(v) => setAsk(v)} />
      ) : <SeenSettings d={d} words={words} />}

      {can ? (
        <div className="set-act set-act-l cn-end">
          <button type="button" className="btn" disabled={busy} onClick={() => setAsk('disconnect')}>Disconnect</button>
        </div>
      ) : null}

      {ask === 'disconnect' ? (
        <ConfirmSheet id="cn-dc" title={`Disconnect ${d.bot_username}?`} confirmLabel="Disconnect" busy={busy}
          body={words.disconnectBody(d)}
          onClose={() => setAsk(null)}
          onConfirm={() => void (async () => {
            setBusy(true);
            try { await disconnect(d.id); toast(`${d.bot_username} is disconnected`); setAsk(null); onGone(); }
            catch (e) { toast(say(e, TRIED)); }
            finally { setBusy(false); }
          })()} />
      ) : ask ? (
        <ConfirmSheet id="cn-open" title={ask.dm ? 'Let anyone message it?' : `Work in any ${words.group}?`} confirmLabel="Allow" busy={busy}
          body={ask.dm
            ? words.openDm
            : `Any ${words.group} someone adds the bot to can make it work, without your approval, and each request is paid for by your organization.`}
          onClose={() => setAsk(null)}
          onConfirm={() => { const p = ask.dm ? { dm_policy: ask.dm } : { group_policy: ask.group }; setAsk(null); void act(() => changeSettings(d.id, p), 'Saved'); }} />
      ) : null}
    </div>
  );
}

/** For one who may see it but not change it: who connected it, so they know whom to ask. */
export function ViewOnly({ c }: { c: Connection }) {
  return (
    <p className="set-hint">{c.owner_name
      ? <>{c.status === 'connecting' ? 'Being connected by' : 'Connected by'} <b>{c.owner_name}</b>. Only they or an Admin can change it.</>
      : 'Only the person who connected it or an Admin can change it.'}</p>
  );
}

/** What it keeps from an approved group, and for how long (the server's figure; none shown without it). */
function Kept({ d, group }: { d: ConnectionDetail; group: string }) {
  const days = d.message_keep_days;
  const all = d.live.reads_all_group_messages;
  // privacy mode unknown (Telegram not read just now): no claim either way, as Health shows no row then
  if (!days || d.settings.group_policy === 'disabled' || (all !== true && all !== false)) return null;
  const span = `${days} day${days === 1 ? '' : 's'}`;
  return (
    <p className="set-hint">{all
      ? `It reads every message in a ${group} you approve and keeps them for ${span}, so it can follow the conversation.`
      : `It keeps the messages it receives in a ${group} for ${span}, so it can follow the conversation.`}</p>
  );
}

/** The people who may message it directly: added ahead, or let in with a code. */
function People({ d, words, busy, act }: { d: ConnectionDetail; words: Words; busy: boolean; act: Act }) {
  const [who, setWho] = useState('');
  const [code, setCode] = useState('');
  const waiting = d.pairing.filter((p) => p.expires_at && Number(p.expires_at) * 1000 > Date.now());
  const add = async () => {
    if (!who.trim()) return;
    if (await act(() => decidePeer(d.id, { kind: 'user', external_id: who.trim(), state: 'allowed' }), 'Added')) setWho('');
  };
  const approve = async () => {
    if (!code.trim()) return;
    if (await act(() => approveCode(d.id, code), 'Approved')) setCode('');
  };
  return (
    <div className="set-mgr">
      <p className="set-sub">People</p>
      {/* each field under its own label, the row's width, its button at its end (as the bot token's row) */}
      <div className="set-f cn-f">
        <label className="set-lb" htmlFor="cn-who">{words.person.label}</label>
        <div className="pb-row cn-add">
          <input id="cn-who" className="keyname cn-who" aria-describedby="cn-who-h"
            value={who} maxLength={words.person.maxLength} autoComplete="off" spellCheck={false} onChange={(e) => setWho(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void add(); } }} />
          <button type="button" className="btn small primary" disabled={busy || !who.trim()} onClick={() => void add()}>Add</button>
        </div>
        <p className="set-hint" id="cn-who-h">{words.person.hint}</p>
      </div>
      {waiting.length ? (
        <p className="set-hint">{waiting.length === 1 ? `${waiting[0].title || 'Someone'} is waiting with a code.` : `${waiting.length} people are waiting with a code: ${waiting.map((p) => p.title || 'someone').join(', ')}.`}</p>
      ) : null}
      {d.settings.dm_policy === 'pairing' || waiting.length ? (
        <div className="set-f cn-f">
          <label className="set-lb" htmlFor="cn-code">Code</label>
          <div className="pb-row cn-add">
            <input id="cn-code" className="keyname cn-code" value={code} maxLength={16} autoComplete="off"
              spellCheck={false} onChange={(e) => setCode(e.target.value.toUpperCase())}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void approve(); } }} />
            <button type="button" className="btn small" disabled={busy || !code.trim()} onClick={() => void approve()}>Approve</button>
          </div>
        </div>
      ) : null}
      {d.people.map((p) => (
        <PeerRow key={p.external_id} p={p} words={words} busy={busy}
          onDecide={(state) => void act(() => decidePeer(d.id, { kind: 'user', external_id: p.external_id, state }))} />
      ))}
    </div>
  );
}

/** The people list as one who can't change it sees it: who may message it, and who is waiting. */
function SeenPeople({ d, words }: { d: ConnectionDetail; words: Words }) {
  const waiting = d.pairing.filter((p) => p.expires_at && Number(p.expires_at) * 1000 > Date.now());
  return (
    <div className="set-mgr">
      <p className="set-sub">People</p>
      {waiting.length ? (
        <p className="set-hint">{waiting.length === 1 ? `${waiting[0].title || 'Someone'} is waiting with a code.` : `${waiting.length} people are waiting with a code: ${waiting.map((p) => p.title || 'someone').join(', ')}.`}</p>
      ) : null}
      {d.people.length ? d.people.map((p) => <PeerRow key={p.external_id} p={p} words={words} busy={false} />)
        : <p className="set-hint">No one yet.</p>}
    </div>
  );
}

/** A person's name, or a group's title, and the ID the platform knows them by. */
function names(p: Peer, words: Words): [string, string] {
  if (p.kind === 'group') return [words.groupTitle(p), `ID ${p.external_id}`];
  if (words.personNames) return words.personNames(p);
  if (p.waiting_first_message) return [p.external_id, 'Waiting for their first message'];
  const handle = p.username ? `@${p.username}` : '';
  const id = `ID ${p.external_id}`;
  const label = p.title || handle || id;
  return [label, [label === id ? '' : id, p.title ? handle : ''].filter(Boolean).join(' · ')];
}

/** onDecide absent: seen, not changed (no Allow or Block). */
function PeerRow({ p, words, busy, onDecide }: { p: Peer; words: Words; busy: boolean; onDecide?: (s: 'allowed' | 'blocked') => void }) {
  const [label, sub] = names(p, words);
  const pill = p.left ? <span className="pill neutral">Removed from it</span>
    : p.state === 'allowed' ? <span className="pill ok">Allowed</span>
      : p.state === 'blocked' ? <span className="pill neutral">Blocked</span>
        : <span className="pill run">{onDecide ? 'Waiting for you' : 'Waiting for approval'}</span>;
  return (
    <div className="set-row rcv">
      <span className="rcv-n"><b>{label}</b>{sub ? <small>{sub}</small> : null}</span>
      {pill}
      {p.left || !onDecide ? null : p.state !== 'allowed'
        ? <button type="button" className="btn small" disabled={busy} onClick={() => onDecide('allowed')}>Allow</button>
        : <button type="button" className="btn small" disabled={busy} onClick={() => onDecide('blocked')}>Block</button>}
    </div>
  );
}

const DM_WORDS: Record<DmPolicy, string> = {
  pairing: 'With an approved code', allowlist: 'Only people already allowed', open: 'Anyone', disabled: 'Nobody',
};

/** The settings as one who can't change them sees them. */
function SeenSettings({ d, words }: { d: ConnectionDetail; words: Words }) {
  return (
    <div className="set-mgr">
      <p className="set-sub">Settings</p>
      <div className="set-row"><span className="set-l">Direct messages</span><span className="set-v">{DM_WORDS[d.settings.dm_policy]}</span></div>
      {words.dmOnly ? null : <div className="set-row"><span className="set-l">{words.group[0].toUpperCase() + words.group.slice(1)}s</span><span className="set-v">{words.groupWords[d.settings.group_policy]}</span></div>}
    </div>
  );
}

function Settings({ d, words, busy, onChange, onAskOpen }: { d: ConnectionDetail; words: Words; busy: boolean;
  onChange: (p: Partial<ConnectionDetail['settings']>) => void; onAskOpen: (v: { dm?: DmPolicy; group?: GroupPolicy }) => void }) {
  return (
    <div className="set-mgr">
      <p className="set-sub">Settings</p>
      <div className="set-row">
        <label className="set-l" htmlFor="cn-dm">Direct messages</label>
        <select id="cn-dm" className="keyname plain" value={d.settings.dm_policy} disabled={busy}
          onChange={(e) => { const v = e.target.value as DmPolicy; if (v === 'open') onAskOpen({ dm: v }); else onChange({ dm_policy: v }); }}>
          {(words.dmPolicies || (Object.keys(DM_WORDS) as DmPolicy[])).map((k) => <option key={k} value={k}>{DM_WORDS[k]}</option>)}
        </select>
      </div>
      {words.dmOnly ? null : <div className="set-row">
        <label className="set-l" htmlFor="cn-gp">{words.group[0].toUpperCase() + words.group.slice(1)}s</label>
        <select id="cn-gp" className="keyname plain" value={d.settings.group_policy} disabled={busy}
          onChange={(e) => { const v = e.target.value as GroupPolicy; if (v === 'open') onAskOpen({ group: v }); else onChange({ group_policy: v }); }}>
          {(Object.keys(words.groupWords) as GroupPolicy[]).map((k) => <option key={k} value={k}>{words.groupWords[k]}</option>)}
        </select>
      </div>}
    </div>
  );
}
