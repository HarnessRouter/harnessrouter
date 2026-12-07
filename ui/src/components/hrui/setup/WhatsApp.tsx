'use client';
// Publish › WhatsApp on the setup page (setup/Publish.tsx): the harness on the person's own WhatsApp Business
// number, through their own Meta app. Until it is connected the row is one line and three steps: what to prepare in
// Meta, what the harness does for the team with the attestation (both required: the server keeps who confirmed,
// when and which wording), and the credentials. Saving them sets the number's callback; when Meta won't take it from
// the server, a fourth step shows the callback to paste in Meta, and the page moves on by itself once the first
// message arrives. Then it runs as Telegram's and Slack's do (setup/Connection.tsx, in WhatsApp's words: direct
// messages only, people by phone number), with how it works on WhatsApp.
// A number Meta stopped accepting (its token revoked) takes new credentials here.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  canManage, disconnect, getConnection, looksLikeAppSecret, looksLikeMetaId, looksLikeMetaToken, resumeConnection,
  saveWhatsAppCredentials, startWhatsApp, USE_MAX, USE_MIN, type Connection, type ConnectionDetail, type Peer,
  type WhatsAppCallback,
} from '@/lib/tag';
import { ConfirmSheet } from '../Sheet';
import { Skel, SkRows } from '../Skel';
import { HxStep } from '../start/Steps';
import { toast } from '../toast';
import { ChannelPill, ListState, Manage, say, TRIED, ViewOnly, type Act, type ConnectionsState, type Words } from './Connection';

const LIVE_POLL_MS = 5000;

// Meta's own pages, each checked to open on 2026-11-15
const META = {
  start: 'https://developers.facebook.com/docs/whatsapp/cloud-api/get-started',
  systemUsers: 'https://www.facebook.com/business/help/503306463479099',
  tokens: 'https://developers.facebook.com/docs/whatsapp/access-tokens',
  basic: 'https://developers.facebook.com/docs/development/create-an-app/app-dashboard/basic-settings',
  webhooks: 'https://developers.facebook.com/docs/whatsapp/cloud-api/guides/set-up-webhooks',
  errors: 'https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes',
  pricing: 'https://developers.facebook.com/docs/whatsapp/pricing',
  terms: 'https://www.whatsapp.com/legal/business-terms',
  platformTerms: 'https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform',
};
const ext = { target: '_blank', rel: 'noreferrer' } as const;

/** People on WhatsApp: by name, with their number when they share it. */
function personNames(p: Peer): [string, string] {
  if (p.waiting_first_message) return [p.external_id.replace(/^tel:/, ''), 'Waiting for their first message'];
  const phone = p.phone || '';
  const label = p.title || phone || 'WhatsApp user';
  return [label, !phone ? 'No phone number shared' : label === phone ? '' : phone];
}

const WORDS: Words = {
  platform: 'WhatsApp',
  group: 'group',
  groupWords: { allowlist: 'Groups you approve', open: 'Any group', disabled: 'No groups' },
  errorLine: 'Meta no longer accepts this number’s token: it expired or was revoked. Create a new system-user token, then paste the credentials again here.',
  noGroups: () => '',
  groupTitle: (p) => p.title || 'A group',
  person: {
    label: 'Phone number', maxLength: 32,
    hint: <>In international format, e.g. +1 555 010 0001. Someone who hides their number on WhatsApp can&rsquo;t be added this way: ask them to message the number, then approve their code.</>,
  },
  // not offered on WhatsApp (the server refuses open admission there too); kept for the shape
  openDm: 'Anyone who messages this number could make it work.',
  dmPolicies: ['pairing', 'allowlist', 'disabled'],
  disconnectBody: () => 'It stops answering on WhatsApp, and the people you let in are forgotten. Messages to the number go back to where they went before. The number and your Meta app stay as they are.',
  dmOnly: true,
  personNames,
};

/** The number's state as a pill. */
export function WhatsAppPill({ t }: { t: ConnectionsState }) {
  return <ChannelPill t={t} channel="whatsapp" />;
}

/** Publish › WhatsApp's body: what to know and the steps to connect a number, or the connected number to run. */
export function WhatsAppBody({ harness, name, t }: { harness: string; name: string; t: ConnectionsState }) {
  if (!t.read) return <ListState t={t} />;
  const s = t.of('whatsapp');
  if (s && s.status !== 'connecting') {
    return <Manage key={s.id} c={s} words={WORDS} health={(d) => <Health d={d} />} fix={(d, act) => <Fix d={d} act={act} />}
      onGone={() => t.gone(s.id)} onState={(status) => t.added({ ...s, status })} />;
  }
  if (s && !canManage(s)) {
    return <><p className="pb-ds">A WhatsApp number is being connected for it.</p><ViewOnly c={s} /></>;
  }
  return (
    <>
      <p className="pb-ds">It answers on your team&rsquo;s WhatsApp Business number: message the number and {name} gets to work. Each chat shows in Tasks.</p>
      <ConnectWhatsApp key={s?.id || 'new'} harness={harness} acct={s} onChange={t.added} onGone={() => s && t.gone(s.id)} />
    </>
  );
}

// ── connect ──────────────────────────────────────────────────────────────────
function ConnectWhatsApp({ harness, acct, onChange, onGone }: {
  harness: string; acct: Connection | null; onChange: (c: Connection) => void; onGone: () => void;
}) {
  const [d, setD] = useState<ConnectionDetail | null>(null);
  const [callback, setCallback] = useState<WhatsAppCallback | null>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [failed, setFailed] = useState(false);

  const changed = useRef(onChange);
  changed.current = onChange;
  const id = acct?.id || '';
  // a number already waiting: its stated use, whether its credentials are in, and the callback to paste if Meta
  // wouldn't take it from the server, as the server says
  const load = useCallback(async () => {
    if (!id) return;
    try {
      const got = await getConnection(id);
      setD(got); setFailed(false);
      if (got.callback) setCallback(got.callback);
      if (got.status !== 'connecting') { toast(`${got.bot_username} is connected`); changed.current(got); }
    } catch { setFailed(true); /* once read, the steps stay as they were, read again on the next tick */ }
  }, [id]);
  useEffect(() => { void load(); }, [load]);
  // pasted in Meta: the first message makes it live, so read until it has
  useEffect(() => {
    if (!callback) return;
    const t = window.setInterval(() => { if (document.visibilityState === 'visible') void load(); }, LIVE_POLL_MS);
    return () => window.clearInterval(t);
  }, [callback, load]);

  const saved = (c: Connection & { callback?: WhatsAppCallback }) => {
    if (c.status !== 'connecting') { toast(`${c.bot_username} is connected`); onChange(c); return; }
    if (c.callback) setCallback(c.callback);
    void load();
  };
  const startOver = async () => {
    if (!acct) return;
    setBusy(true);
    try { await disconnect(acct.id); setOver(false); onGone(); }
    catch (e) { toast(say(e, TRIED)); }
    finally { setBusy(false); }
  };

  // never read yet: nothing reads it again on its own (the poll waits for a callback), so a failed read says so
  if (acct && !d) {
    return failed
      ? <p className="set-err" role="alert">This connection could not be read just now. <button type="button" className="link-q inl" onClick={() => void load()}>Try again</button></p>
      : <Skel label="Loading"><SkRows n={3} lead={false} /></Skel>;
  }
  const credsIn = !!d?.credentials_saved;
  return (
    <>
      <ol className="hx pb-steps">
        <HxStep n={1} state={acct ? 'built' : 'next'} title="Prepare in Meta" sum={acct ? 'Ready' : undefined}>
          <Prepare />
        </HxStep>
        {/* done, the stated use stays the step's body, where it wraps: a summary is one line that never does */}
        <HxStep n={2} state={acct ? 'built' : 'next'} title="Say what it does for your team">
          {acct ? <p>{d?.use_text}</p> : <Use harness={harness} onStarted={onChange} />}
        </HxStep>
        <HxStep n={3} state={!acct ? 'empty' : credsIn ? 'built' : 'next'} title="Paste the credentials" sum={credsIn ? 'Saved' : undefined}>
          {acct ? <Credentials id={acct.id} onSaved={saved} /> : <p>The token, the phone number ID, the WhatsApp Business account ID and the App Secret, from step 1.</p>}
        </HxStep>
        {callback ? (
          <HxStep n={4} state="next" title="Paste the callback in Meta">
            <PasteCallback cb={callback} />
          </HxStep>
        ) : null}
      </ol>
      {acct ? (
        <div className="pb-act"><button type="button" className="link-q" onClick={() => setOver(true)} disabled={busy}>Start over</button></div>
      ) : null}
      {over ? (
        <ConfirmSheet id="wa-over" title="Start over?" confirmLabel="Start over" busy={busy}
          body="The steps begin again. Your Meta app and number stay as they are."
          onClose={() => setOver(false)} onConfirm={() => void startOver()} />
      ) : null}
    </>
  );
}

/** What Meta needs first, each linked to Meta's own docs. The system user being given both the app and the
 *  WhatsApp account is said plainly: a token without the account is still made and valid, but can't see the number. */
function Prepare() {
  return (
    <ul className="wa-list">
      <li>A Meta developer account and an app with WhatsApp added, with your WhatsApp Business number on it. <a className="link-q inl" href={META.start} {...ext}>Meta&rsquo;s guide</a></li>
      <li>A system user that has been given <b>both</b> the app and the WhatsApp account: Business settings › System users › Assign assets, with full control. Given only the app, its token is still made but can&rsquo;t see the number. <a className="link-q inl" href={META.systemUsers} {...ext}>System users</a></li>
      <li>That system user&rsquo;s token, with the <code>whatsapp_business_messaging</code> and <code>whatsapp_business_management</code> permissions. <a className="link-q inl" href={META.tokens} {...ext}>Tokens</a></li>
      <li>Your app&rsquo;s App Secret: in the app, <b>App settings › Basic</b> › App secret. <a className="link-q inl" href={META.basic} {...ext}>Where to find it</a></li>
    </ul>
  );
}

/** The use and the attestation, both required before anything starts. The wording is the one the server records
 *  with the attestation: change one, change the other. */
function Use({ harness, onStarted }: { harness: string; onStarted: (c: Connection) => void }) {
  const [use, setUse] = useState('');
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const n = use.trim().replace(/\s+/g, ' ').length;
  const ready = n >= USE_MIN && n <= USE_MAX && agreed;
  const go = async () => {
    if (!ready) return;
    setBusy(true); setErr('');
    try { onStarted(await startWhatsApp(harness, { use_text: use.trim(), attested: true })); }
    catch (e) { setErr(say(e, TRIED)); }
    finally { setBusy(false); }
  };
  return (
    <>
      <div className="set-f">
        <label className="set-lb" htmlFor="wa-use">What does this harness do for your team?</label>
        <textarea id="wa-use" className="keyname pb-full wa-use" rows={2} maxLength={USE_MAX} value={use}
          placeholder="e.g. Daily store reports and stock lookups" aria-describedby="wa-use-h"
          onChange={(e) => { setUse(e.target.value); setErr(''); }} />
        <p className="set-hint" id="wa-use-h">{n < USE_MIN ? `At least ${USE_MIN} characters.` : `${n} of ${USE_MAX}`}</p>
      </div>
      <label className="wa-check">
        <input type="checkbox" checked={agreed} onChange={(e) => { setAgreed(e.target.checked); setErr(''); }} />
        <span>This number serves my own business or team. I&rsquo;m not offering a general AI assistant to the public on WhatsApp. I&rsquo;ve read <a className="link-q inl" href={META.platformTerms} {...ext}>Meta&rsquo;s terms for the WhatsApp Business Platform</a>, including its rules on AI.</span>
      </label>
      {err ? <p className="set-err" role="alert">{err}</p> : null}
      <div className="pb-act pb-wide">
        <button type="button" className="btn primary" onClick={() => void go()} disabled={busy || !ready}>{busy ? 'Starting…' : 'Continue'}</button>
      </div>
    </>
  );
}

type Field = 'token' | 'pnid' | 'waba' | 'secret';

// Where the token comes from. Connecting, step 1 is on the page; a number whose token Meta stopped accepting shows the
// form alone (Fix), so there it says where to make a new one ("from step 1" would point at no step).
const TOKEN_FROM = {
  connect: { hint: <>The system user&rsquo;s token, from step 1.</>, missing: 'Paste the system user’s token from step 1.' },
  renew: {
    hint: <>A new token for the same system user: Business settings › System users › the user › Generate token. <a className="link-q inl" href={META.tokens} {...ext}>Tokens</a></>,
    missing: 'Paste a new token for the system user (Business settings › System users › Generate token).',
  },
};

/** The four credentials, checked by the server with Meta, in this order. Pasting new ones later rotates them,
 *  for the same number only. Saved, they are never shown again. */
function Credentials({ id, onSaved, renew = false }: {
  id: string; onSaved: (c: Connection & { callback?: WhatsAppCallback }) => void; renew?: boolean;
}) {
  const from = TOKEN_FROM[renew ? 'renew' : 'connect'];
  const [v, setV] = useState<Record<Field, string>>({ token: '', pnid: '', waba: '', secret: '' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ on: Field | 'form'; text: string } | null>(null);
  const go = async () => {
    if (!looksLikeMetaToken(v.token)) { setErr({ on: 'token', text: from.missing }); return; }
    if (!looksLikeMetaId(v.pnid)) { setErr({ on: 'pnid', text: 'The phone number ID is a number. Copy it from your app’s WhatsApp › API Setup page.' }); return; }
    if (!looksLikeMetaId(v.waba)) { setErr({ on: 'waba', text: 'The WhatsApp Business account ID is a number. Copy it from your app’s WhatsApp › API Setup page.' }); return; }
    if (!looksLikeAppSecret(v.secret)) { setErr({ on: 'secret', text: 'Paste the App Secret from your app’s App settings › Basic page.' }); return; }
    setBusy(true); setErr(null);
    try {
      const c = await saveWhatsAppCredentials(id, {
        token: v.token.trim(), phone_number_id: v.pnid.trim(), waba_id: v.waba.trim(), app_secret: v.secret.trim(),
      });
      setV({ token: '', pnid: '', waba: '', secret: '' }); onSaved(c);
    } catch (e) {
      const text = say(e, TRIED);
      // the field named most precisely first: "that phone number ID wasn't found, or this token's system user…"
      const on: Field | 'form' = /phone number ID/i.test(text) ? 'pnid' : /Business account ID/i.test(text) ? 'waba'
        : /App Secret/i.test(text) ? 'secret' : /token/i.test(text) ? 'token' : 'form';
      setErr({ on, text });
    } finally { setBusy(false); }
  };
  const enter = (e: React.KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); void go(); } };
  const field = (k: Field, label: string, hint: React.ReactNode, secret: boolean) => (
    <div className="set-f">
      <label className="set-lb" htmlFor={`wa-${k}-${id}`}>{label}</label>
      <input id={`wa-${k}-${id}`} className={`keyname pb-full${err?.on === k ? ' bad' : ''}`} type={secret ? 'password' : 'text'}
        inputMode={secret ? undefined : 'numeric'} autoComplete="off" spellCheck={false} value={v[k]} aria-invalid={err?.on === k}
        aria-describedby={`wa-${k}-h-${id}`} onChange={(e) => { setV({ ...v, [k]: e.target.value }); setErr(null); }} onKeyDown={enter} />
      <p className="set-hint" id={`wa-${k}-h-${id}`}>{hint}</p>
    </div>
  );
  return (
    <>
      {field('token', 'Token', from.hint, true)}
      {field('pnid', 'Phone number ID', <>In your app: <b>WhatsApp › API Setup</b>, the ID under the number (not the number itself).</>, false)}
      {field('waba', 'WhatsApp Business account ID', <>On the same page.</>, false)}
      {field('secret', 'App Secret', <>In your app: <b>App settings › Basic</b> › App secret: click Show, then copy it. <a className="link-q inl" href={META.basic} {...ext}>Where to find it</a></>, true)}
      {err ? <p className="set-err" role="alert">{err.text}</p> : null}
      <div className="pb-act pb-wide">
        <button type="button" className="btn primary" onClick={() => void go()} disabled={busy}>{busy ? 'Checking with Meta…' : 'Save'}</button>
      </div>
      <p className="set-hint">Stored encrypted. They are never shown again.</p>
    </>
  );
}

/** Meta wouldn't let the server set the number's callback, so the owner pastes it as the app's.
 *  Then every number on that app sends its messages here, and only this one's are answered. */
function PasteCallback({ cb }: { cb: WhatsAppCallback }) {
  const copy = async (s: string) => {
    try { await navigator.clipboard.writeText(s); toast('Copied'); }
    catch { toast('Couldn’t copy automatically. Select it and copy.'); }
  };
  return (
    <>
      <p>Meta didn&rsquo;t let HarnessRouter set where this number&rsquo;s messages go. In your app, open <b>WhatsApp › Configuration</b>, click <b>Edit</b> beside Webhook, paste these two, then <b>Verify and save</b>. Then subscribe to the <b>messages</b> field. <a className="link-q inl" href={META.webhooks} {...ext}>Meta&rsquo;s guide</a></p>
      <div className="pb-card">
        <small>Callback URL</small>
        <div className="pb-row"><code className="wa-val">{cb.url}</code><button type="button" className="btn small" onClick={() => void copy(cb.url)}>Copy</button></div>
        <small>Verify token</small>
        <div className="pb-row"><code className="wa-val">{cb.verify_token}</code><button type="button" className="btn small" onClick={() => void copy(cb.verify_token)}>Copy</button></div>
      </div>
      <p className="set-hint">Pasted there, messages to every number on this Meta app come here, and only this number&rsquo;s are answered: use an app that serves only this number.</p>
      <p className="set-hint"><span className="pill run"><span className="dot run" />Waiting for the first message</span> Send the number a message. This moves on by itself once it arrives.</p>
    </>
  );
}

// ── a connected number ───────────────────────────────────────────────────────
/** What Meta says about the number now, the stated use (read-only), and how it works on WhatsApp. */
function Health({ d }: { d: ConnectionDetail }) {
  const l = d.live;
  const v = l.token_ok === false
    ? <span className="say-bad">Meta no longer accepts its token.</span>
    : l.token_ok ? [l.number, l.verified_name].filter(Boolean).join(' · ') || 'Connected'
      : <span className="cn-dim">Couldn&rsquo;t check just now</span>;
  const when = d.attested_at ? new Date(Number(d.attested_at) * 1000).toLocaleDateString() : '';
  // the last message to a person Meta refused, until one goes: without it, every reply can be refused while this reads Connected
  const sf = d.send_failed;
  const sfAt = sf && Number(sf.at) > 0 ? new Date(Number(sf.at) * 1000).toLocaleString() : '';
  return (
    <>
      <div className="cn-rows">
        <div className="set-row"><span className="set-l">WhatsApp</span><span className="set-v cn-wrapv">{v}</span></div>
        {sf ? (
          <div className="set-row"><span className="set-l">Replies</span><span className="set-v cn-wrapv">
            <span className="say-bad">Meta refused the last message to someone{sf.code && sf.code !== '?' ? ` (code ${sf.code})` : ''}. People may not be getting answers.</span>
            <small className="cn-dim">{sfAt ? `${sfAt}. ` : ''}This clears once a message goes through. <a className="link-q inl" href={META.errors} {...ext}>What Meta&rsquo;s codes mean</a></small>
          </span></div>
        ) : null}
        {d.use_text ? (
          <div className="set-row"><span className="set-l">What it does</span><span className="set-v cn-wrapv">{d.use_text}{when ? <small className="wa-when">Confirmed {when}</small> : null}</span></div>
        ) : null}
      </div>
      <HowItWorks />
    </>
  );
}

function HowItWorks() {
  return (
    <div className="set-mgr">
      <h3 className="set-sub">How it works</h3>
      <ul className="wa-list">
        <li><b>While it works:</b> 👀 on your message and &ldquo;typing…&rdquo;, which may blink every half minute; it&rsquo;s still working. Long tasks get a message with a <b>Stop</b> button. You can also reply <code>stop</code> at any time.</li>
        <li><b>When it&rsquo;s done:</b> the answer comes as a reply to your message, and 👀 changes to ✅ (⚠️ if it stopped or failed).</li>
        <li><b>24-hour rule:</b> WhatsApp only lets a business reply within 24 hours of someone&rsquo;s last message. A result that finishes later is kept and sent the next time they write.</li>
        <li><b>After an interruption:</b> messages that arrived while the service was down aren&rsquo;t started. The sender is asked to send them again.</li>
        <li><b>Some people hide their phone number.</b> Adding them by number won&rsquo;t work; ask them to message the number and approve their pairing request.</li>
        <li><b>Text first.</b> Photos, voice messages and files reach the harness as their caption or a short placeholder, not their contents. Sending files back isn&rsquo;t supported yet.</li>
      </ul>
    </div>
  );
}

/** A number Meta stopped accepting: new credentials, then it resumes. */
function Fix({ d, act }: { d: ConnectionDetail; act: Act }) {
  if (d.status !== 'error') return null;
  return <div className="set-mgr"><Credentials id={d.id} renew onSaved={() => void act(() => resumeConnection(d.id), 'Resumed')} /></div>;
}
