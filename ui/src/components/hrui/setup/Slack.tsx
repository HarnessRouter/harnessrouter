'use client';
// Publish › Slack on the setup page (setup/Publish.tsx): the harness as its own Slack app, the person's own, made from
// a manifest the server fills in (its name, what it may read and send, and the address Slack sends its events to).
// Three steps connect it: create the app (Slack's create page opens with the manifest filled in, or it is copied),
// paste its bot token and signing secret, then let Slack reach it (Retry in Event Subscriptions, or invite it to a
// channel); the page moves on by itself once the first signed request makes it live. A connection waiting there is
// picked up where it stopped. Then it runs as Telegram's does (setup/Connection.tsx, in Slack's words); one Slack
// stopped accepting (the app removed, its token revoked) takes new credentials here. An app someone else is still
// connecting is theirs to finish: the others see who, and wait.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  canManage, disconnect, getConnection, looksLikeSigningSecret, looksLikeSlackToken, resumeConnection, saveSlackCredentials,
  slackAppLink, startSlack, type Connection, type ConnectionDetail,
} from '@/lib/tag';
import { ConfirmSheet } from '../Sheet';
import { Skel, SkRows } from '../Skel';
import { HxStep } from '../start/Steps';
import { toast } from '../toast';
import { ChannelPill, ListState, Manage, say, TRIED, ViewOnly, type Act, type ConnectionsState, type Words } from './Connection';

const LIVE_POLL_MS = 5000;

const WORDS: Words = {
  platform: 'Slack',
  group: 'channel',
  groupWords: { allowlist: 'Channels you approve', open: 'Any channel', disabled: 'No channels' },
  errorLine: 'Slack no longer accepts this app: it was removed from your workspace, or its token was revoked. If it was removed, install it again in Slack, then paste its bot token and signing secret here.',
  noGroups: (d) => `Invite ${d.bot_username} to a channel in Slack with /invite. It will show here for you to approve. Anyone in an approved channel can mention it.`,
  groupTitle: (p) => (p.title ? `#${p.title}` : 'A channel'),
  person: {
    label: 'Member ID or email', maxLength: 120,
    hint: <>To find someone&rsquo;s member ID in Slack, open their profile, then &#8943; › Copy member ID. Or have them message the app for a code.</>,
  },
  openDm: 'Anyone in your Slack workspace can make it work, without a code, and each request is paid for by your organization.',
  disconnectBody: () => 'It stops answering in Slack, and the people and channels you let in are forgotten. The app stays in your Slack workspace: delete it there too (Basic Information › Delete App), or connect it again later.',
};

/** The app's state as a pill. */
export function SlackPill({ t }: { t: ConnectionsState }) {
  return <ChannelPill t={t} channel="slack" />;
}

/** Publish › Slack's body: the steps to connect an app (and where they stopped), or the connected app to run. */
export function SlackBody({ harness, name, t }: { harness: string; name: string; t: ConnectionsState }) {
  if (!t.read) return <ListState t={t} />;
  const s = t.of('slack');
  if (s && s.status !== 'connecting') {
    return <Manage key={s.id} c={s} words={WORDS} health={(d) => <Health d={d} />} fix={(d, act) => <Fix d={d} act={act} />}
      onGone={() => t.gone(s.id)} onState={(status) => t.added({ ...s, status })} />;
  }
  if (s && !canManage(s)) {
    return <><p className="pb-ds">A Slack app is being connected for it.</p><ViewOnly c={s} /></>;
  }
  return (
    <>
      <p className="pb-ds">It joins Slack as its own app: mention it in a channel, or message it, and it gets to work there. Each chat shows in Tasks.</p>
      <ConnectSlack key={s?.id || 'new'} harness={harness} name={name} acct={s} onChange={t.added} onGone={() => s && t.gone(s.id)} />
    </>
  );
}

/** The names Slack will show, as the manifest carries them: the server keeps only the characters and the length
 *  Slack takes, so they can differ from the harness's own name. */
function slackNames(manifest: Record<string, unknown>): { app: string; bot: string } {
  const info = manifest.display_information as { name?: string } | undefined;
  const bot = (manifest.features as { bot_user?: { display_name?: string } } | undefined)?.bot_user?.display_name;
  const app = info?.name ?? '';
  return { app, bot: bot ?? app };
}

/** Where Slack sends the app's events, as the manifest the server filled in says (this server's own public address;
 *  never written here, so a server reached at another address shows that one). Empty when the manifest has none. */
function slackHook(manifest: Record<string, unknown> | null): string {
  const url = (manifest?.settings as { event_subscriptions?: { request_url?: unknown } } | undefined)?.event_subscriptions?.request_url;
  return typeof url === 'string' ? url : '';
}

/** Said before Open Slack only when Slack's names differ from the harness's, so the app isn't a surprise there. */
function RenamedNote({ name, manifest }: { name: string; manifest: Record<string, unknown> }) {
  const { app, bot } = slackNames(manifest);
  const own = name.trim();
  if (!app || (app === own && bot === own)) return null;
  return app === bot
    ? <> In Slack it will be named <b>{app}</b>, since Slack limits the characters and the length of a name. You can rename it there.</>
    : <> In Slack the app will be named <b>{app}</b> and its bot <b>{bot}</b>, since Slack limits the characters and the length of names. You can rename them there.</>;
}

// ── connect ──────────────────────────────────────────────────────────────────
function ConnectSlack({ harness, name, acct, onChange, onGone }: {
  harness: string; name: string; acct: Connection | null;
  onChange: (c: Connection) => void; onGone: () => void;
}) {
  const [d, setD] = useState<ConnectionDetail | null>(null);
  const [manifest, setManifest] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [over, setOver] = useState(false);
  const [failed, setFailed] = useState(false);

  const changed = useRef(onChange);
  changed.current = onChange;
  const id = acct?.id || '';
  // a connection already waiting: its manifest and whether its credentials are in, as the server says
  const load = useCallback(async () => {
    if (!id) return;
    try {
      const got = await getConnection(id);
      setD(got); setFailed(false);
      if (got.manifest) setManifest(got.manifest);
      if (got.status !== 'connecting') { toast(`${got.bot_username} is connected`); changed.current(got); }
    } catch { setFailed(true); /* once read, the steps stay as they were, read again on the next tick */ }
  }, [id]);
  useEffect(() => { void load(); }, [load]);
  const saved = !!d?.credentials_saved;
  const hook = slackHook(manifest);
  // once the credentials are in, Slack's first signed request makes it live: read until it has
  useEffect(() => {
    if (!saved) return;
    const t = window.setInterval(() => { if (document.visibilityState === 'visible') void load(); }, LIVE_POLL_MS);
    return () => window.clearInterval(t);
  }, [saved, load]);

  const start = async () => {
    setBusy(true); setErr('');
    try { const c = await startSlack(harness); setManifest(c.manifest); onChange(c); }
    catch (e) { setErr(say(e, TRIED)); }
    finally { setBusy(false); }
  };
  const copy = async () => {
    if (!manifest) return;
    try { await navigator.clipboard.writeText(JSON.stringify(manifest, null, 2)); toast('Copied'); }
    catch { toast('Couldn’t copy automatically. Try again.'); }
  };
  const startOver = async () => {
    if (!acct) return;
    setBusy(true);
    try { await disconnect(acct.id); setOver(false); onGone(); }
    catch (e) { toast(say(e, TRIED)); }
    finally { setBusy(false); }
  };

  // never read yet: nothing reads it again on its own until its credentials are saved, so a failed read says so
  if (acct && !d && !manifest) {
    return failed
      ? <p className="set-err" role="alert">This connection could not be read just now. <button type="button" className="link-q inl" onClick={() => void load()}>Try again</button></p>
      : <Skel label="Loading"><SkRows n={3} lead={false} /></Skel>;
  }
  return (
    <>
      <ol className="hx pb-steps">
        <HxStep n={1} state={acct ? 'built' : 'next'} title="Create the app">
          {manifest ? (
            <>
              <p>Open Slack with {name}&rsquo;s app filled in, choose your workspace, then <b>Next</b> and <b>Create</b>. Slack notes the settings come from outside it: they come from HarnessRouter.<RenamedNote name={name} manifest={manifest} /></p>
              <div className="pb-act">
                <a className="btn primary" href={slackAppLink(manifest)} target="_blank" rel="noreferrer">Open Slack</a>
                <button type="button" className="btn" onClick={() => void copy()}>Copy the manifest</button>
              </div>
              <p className="set-hint">Or paste the manifest in Slack yourself: Your Apps › Create New App › From a manifest.</p>
            </>
          ) : (
            <>
              <p>Slack makes the app from settings filled in here: its name, what it may read and send, and where its messages come to. Creating an app may need your Slack admin.</p>
              <div className="pb-act">
                <button type="button" className="btn primary" onClick={() => void start()} disabled={busy}>{busy ? 'Preparing…' : 'Prepare the app'}</button>
              </div>
              {err ? <p className="set-err" role="alert">{err}</p> : null}
            </>
          )}
        </HxStep>
        <HxStep n={2} state={!acct ? 'empty' : saved ? 'built' : 'next'} title="Paste its bot token and signing secret"
          sum={saved ? 'Saved' : undefined}>
          {acct ? <Credentials id={acct.id} onSaved={() => void load()} /> : <p>Slack shows both once the app is created.</p>}
        </HxStep>
        <HxStep n={3} state={saved ? 'next' : 'empty'} title="Let Slack reach it">
          <p>In your app&rsquo;s <b>Event Subscriptions</b>, click <b>Retry</b> beside the Request URL. Or invite it to a channel with <code>/invite</code>.</p>
          {hook ? <p className="set-hint">Slack sends its messages to <code className="cn-url">{hook}</code>, so that address has to be reachable from the internet.</p> : null}
          {saved ? <p className="set-hint"><span className="pill run"><span className="dot run" />Waiting for Slack</span> This moves on by itself once Slack reaches it.</p> : null}
        </HxStep>
      </ol>
      {acct ? (
        <div className="pb-act"><button type="button" className="link-q" onClick={() => setOver(true)} disabled={busy}>Start over</button></div>
      ) : null}
      {over ? (
        <ConfirmSheet id="sl-over" title="Start over?" confirmLabel="Start over" busy={busy}
          body="The steps begin again. An app you already created stays in Slack: delete it there if you won’t use it."
          onClose={() => setOver(false)} onConfirm={() => void startOver()} />
      ) : null}
    </>
  );
}

/** The app's bot token and signing secret, checked by the server with Slack. Pasting new ones later rotates them. */
function Credentials({ id, onSaved }: { id: string; onSaved: () => void }) {
  const [token, setToken] = useState('');
  const [secret, setSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ on: 'token' | 'secret' | 'form'; text: string } | null>(null);
  const go = async () => {
    if (!looksLikeSlackToken(token)) { setErr({ on: 'token', text: 'Paste the Bot User OAuth Token. It starts with xoxb-.' }); return; }
    if (!looksLikeSigningSecret(secret)) { setErr({ on: 'secret', text: 'Paste the Signing Secret from Basic Information. It is 32 letters and digits.' }); return; }
    setBusy(true); setErr(null);
    try {
      await saveSlackCredentials(id, { bot_token: token.trim(), signing_secret: secret.trim() });
      setToken(''); setSecret(''); onSaved();
    } catch (e) {
      const text = say(e, TRIED);
      setErr({ on: /token/i.test(text) ? 'token' : /secret/i.test(text) ? 'secret' : 'form', text });
    } finally { setBusy(false); }
  };
  const enter = (e: React.KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); void go(); } };
  return (
    <>
      <div className="set-f">
        <label className="set-lb" htmlFor={`sl-token-${id}`}>Bot token</label>
        <input id={`sl-token-${id}`} className={`keyname pb-full${err?.on === 'token' ? ' bad' : ''}`} type="password" autoComplete="off"
          spellCheck={false} placeholder="xoxb-…" value={token} aria-invalid={err?.on === 'token'} aria-describedby={`sl-token-h-${id}`}
          onChange={(e) => { setToken(e.target.value); setErr(null); }} onKeyDown={enter} />
        <p className="set-hint" id={`sl-token-h-${id}`}>In your app: <b>OAuth &amp; Permissions</b> › Bot User OAuth Token.</p>
      </div>
      <div className="set-f">
        <label className="set-lb" htmlFor={`sl-secret-${id}`}>Signing secret</label>
        <input id={`sl-secret-${id}`} className={`keyname pb-full${err?.on === 'secret' ? ' bad' : ''}`} type="password" autoComplete="off"
          spellCheck={false} value={secret} aria-invalid={err?.on === 'secret'} aria-describedby={`sl-secret-h-${id}`}
          onChange={(e) => { setSecret(e.target.value); setErr(null); }} onKeyDown={enter} />
        <p className="set-hint" id={`sl-secret-h-${id}`}><b>Basic Information</b> › App Credentials › Signing Secret: click Show, then copy it.</p>
      </div>
      {err ? <p className="set-err" role="alert">{err.text}</p> : null}
      <div className="pb-act pb-wide">
        <button type="button" className="btn primary" onClick={() => void go()} disabled={busy}>{busy ? 'Checking…' : 'Save'}</button>
      </div>
      <p className="set-hint">Stored encrypted. They are never shown again.</p>
    </>
  );
}

// ── a connected app ──────────────────────────────────────────────────────────
/** What Slack says about the app now. An app reads every message of the channels it is in: no privacy mode. */
function Health({ d }: { d: ConnectionDetail }) {
  const l = d.live;
  const v = l.token_ok === false
    ? <span className="say-bad">Slack no longer accepts its token.</span>
    : l.token_ok ? (l.workspace_name ? `Connected to ${l.workspace_name}` : 'Connected')
      : <span className="cn-dim">Couldn&rsquo;t check just now</span>;
  return <div className="cn-rows"><div className="set-row"><span className="set-l">Slack</span><span className="set-v cn-wrapv">{v}</span></div></div>;
}

/** A connection Slack stopped accepting: new credentials, then it resumes. */
function Fix({ d, act }: { d: ConnectionDetail; act: Act }) {
  if (d.status !== 'error') return null;
  return <div className="set-mgr"><Credentials id={d.id} onSaved={() => void act(() => resumeConnection(d.id), 'Resumed')} /></div>;
}
