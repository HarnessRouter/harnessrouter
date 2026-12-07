'use client';
// Publish › Telegram on the setup page (setup/Publish.tsx): the harness as its own bot, always with the access its
// developer gave it. It connects a bot with three steps to make one, then runs it (setup/Connection.tsx, in
// Telegram's words): what Telegram says about it now, two lists (the people who may message it, the groups it works
// in), its settings, pause and disconnect. A personal assistant is a people list of one. Every figure is the
// server's (lib/tag.ts). The connections are read once for the page (useConnections), so Publish's list says the
// bot's name too.
import { useRef, useState } from 'react';
import { connectTelegram, looksLikeToken, type Connection, type ConnectionDetail } from '@/lib/tag';
import { HxStep } from '../start/Steps';
import { toast } from '../toast';
import { ChannelPill, ListState, Manage, say, TRIED, type ConnectionsState, type Words } from './Connection';

const WORDS: Words = {
  platform: 'Telegram',
  group: 'group',
  groupWords: { allowlist: 'Groups you approve', open: 'Any group', disabled: 'No groups' },
  botLink: (d) => `https://t.me/${encodeURIComponent(d.bot_username.replace(/^@/, ''))}`,
  errorLine: 'The last change didn’t reach Telegram. Resume to try again.',
  noGroups: (d) => `Add ${d.bot_username} to a group in Telegram. It will show here for you to approve. Anyone in an approved group can mention it.`,
  groupTitle: (p) => p.title || 'A group',
  person: {
    label: 'Telegram ID or @username', maxLength: 40,
    hint: <>To find someone&rsquo;s ID, they can message <a className="link-q inl" href="https://t.me/userinfobot" target="_blank" rel="noreferrer">@userinfobot</a> in Telegram. Or have them message this bot for a code.</>,
  },
  openDm: 'Anyone who finds the bot in Telegram can make it work, without a code, and each request is paid for by your organization.',
  disconnectBody: () => 'It stops answering in Telegram, and the people and groups you let in are forgotten. The bot stays yours in @BotFather; you can connect it again.',
};

/** The bot's state as a pill. */
export function TelegramPill({ t }: { t: ConnectionsState }) {
  return <ChannelPill t={t} channel="telegram" />;
}

/** Publish › Telegram's body: the steps to connect a bot, or the connected bot to run. */
export function TelegramBody({ harness, name, t }: { harness: string; name: string; t: ConnectionsState }) {
  if (!t.read) return <ListState t={t} />;
  const tg = t.of('telegram');
  return tg
    ? <Manage key={tg.id} c={tg} words={WORDS} health={(d) => <Health d={d} />} onGone={() => t.gone(tg.id)} onState={(status) => t.added({ ...tg, status })} />
    : (
      <>
        <p className="pb-ds">It joins Telegram as its own account: message it, or mention it in a group, and it gets to work there. Each chat shows in Tasks.</p>
        <ConnectTelegram harness={harness} name={name} onDone={t.added} />
      </>
    );
}

// ── connect ──────────────────────────────────────────────────────────────────
function ConnectTelegram({ harness, name, onDone }: { harness: string; name: string; onDone: (c: Connection) => void }) {
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ on: 'token' | 'form'; text: string } | null>(null);
  const tokenRef = useRef<HTMLInputElement | null>(null);

  const go = async () => {
    if (!looksLikeToken(token)) {
      setErr({ on: 'token', text: 'Paste the token @BotFather gave you. It looks like 123456789:AA…' });
      tokenRef.current?.focus(); return;
    }
    setBusy(true); setErr(null);
    try {
      const c = await connectTelegram(harness, { token: token.trim() });
      toast(`${c.bot_username} is connected`);
      onDone(c);
    } catch (e) {
      const text = say(e, TRIED);
      setErr({ on: /token|BotFather/i.test(text) ? 'token' : 'form', text });
    } finally { setBusy(false); }
  };

  return (
    <ol className="hx pb-steps">
      <HxStep n={1} state="next" title="Create a bot">
        <p>In Telegram, open <a className="link-q inl" href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a>, send <code>/newbot</code>, and choose a name and a username for the bot.</p>
      </HxStep>
      <HxStep n={2} state="next" title="Let it work in groups">
        <p>Send <code>/setjoingroups</code> and choose <b>Enable</b>, then send <code>/setprivacy</code> and choose <b>Disable</b>. Otherwise Telegram passes on only replies to it and commands in a group, not messages that mention it.</p>
      </HxStep>
      <HxStep n={3} state="next" title="Paste the bot token">
        <p>Copy the token @BotFather sends you and paste it here.</p>
        <div className="set-f cn-f">
          <label className="set-lb" htmlFor="cn-token">Bot token</label>
          <div className="pb-row">
            <input id="cn-token" ref={tokenRef} className={`keyname${err?.on === 'token' ? ' bad' : ''}`} type="password"
              autoComplete="off" spellCheck={false} placeholder="123456789:AA…" value={token} aria-label={`Bot token for ${name}`}
              aria-invalid={err?.on === 'token'} aria-describedby={err?.on === 'token' ? 'cn-err' : 'cn-token-h'}
              onChange={(e) => { setToken(e.target.value); setErr(null); }}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void go(); } }} />
            <button type="button" className="btn primary" onClick={() => void go()} disabled={busy}>{busy ? 'Connecting…' : 'Connect'}</button>
          </div>
          <p className="set-hint" id="cn-token-h">Stored encrypted. It is never shown again.</p>
          {err ? <p className="set-err" id="cn-err" role="alert">{err.text}</p> : null}
        </div>
      </HxStep>
    </ol>
  );
}

// ── what Telegram says about it now ──────────────────────────────────────────
function Health({ d }: { d: ConnectionDetail }) {
  const l = d.live;
  const rows: [string, React.ReactNode][] = [];
  if (l.token_ok === false) rows.push(['Telegram', <span key="t" className="say-bad">The token no longer works. Disconnect, then connect again with a new token from @BotFather.</span>]);
  else if (l.token_ok) {
    rows.push(['Telegram', l.delivery === 'failing'
      ? <span key="t" className="say-bad">Messages aren&rsquo;t reaching it right now{l.waiting_updates ? ` (${l.waiting_updates} waiting)` : ''}.</span>
      : 'Connected']);
    // Telegram's privacy mode: with it on, a group passes on only replies to the bot and commands, not
    // mentions. It is the bot's own setting, read live; an admin bot gets every message in that group regardless.
    if (l.reads_all_group_messages !== null && d.settings.group_policy !== 'disabled') {
      rows.push(['In groups', l.reads_all_group_messages ? 'Reads every message' : (
        <span key="g">
          <span className="say-bad"><b>Mentions in groups don&rsquo;t reach it.</b> Send <code>/setprivacy</code> to @BotFather, choose <b>Disable</b>, then remove it from your groups and add it back.</span>
          <small className="cn-dim">If you can&rsquo;t change that, making it an admin of a group works for that group.</small>
        </span>
      )]);
    }
  } else rows.push(['Telegram', <span key="t" className="cn-dim">Couldn&rsquo;t check just now</span>]);
  return (
    <div className="cn-rows">
      {rows.map(([k, v]) => <div className="set-row" key={k}><span className="set-l">{k}</span><span className="set-v cn-wrapv">{v}</span></div>)}
    </div>
  );
}
