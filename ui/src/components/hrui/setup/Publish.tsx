'use client';
// The setup page's Publish tab (as the hosted console's setup page draws it): every way this setup reaches people,
// one row each in the rail where Settings has its layers, the open one beside it. Your app: the Connect your app
// steps, drawn inline (SetUpApp's useConnectSteps, the sheet's own implementation). Telegram: the bot (Telegram.tsx).
// Slack: the app (Slack.tsx). WhatsApp: the team's number (WhatsApp.tsx). The chat rows read this setup's connections
// once (Connection.tsx's useConnections). Only rows with a server behind them are drawn: this console has no Shop
// listings, so no Shop row. Your app claims no state: nothing this console reads says whether an app is connected.
//
// The address carries the open row (?tab=publish&ch=app|telegram|slack|whatsapp; none: Your app). At 860 px and under
// the rail and the open row take turns, as the task list and the open task do: a row opens it, its bar's back returns
// to the rail.
import type { ReactNode } from 'react';
import { partIcon } from '../bricks';
import { useHtml } from '../Markup';
import { tabKeys } from '../tabKeys';
import type { SetupRow } from '../setups';
import { useConnectSteps } from '../SetUpApp';
import { BACK_IC } from './parts';
import { useConnections } from './Connection';
import type { Connection } from '@/lib/tag';
import { SlackBody, SlackPill } from './Slack';
import { TelegramBody, TelegramPill } from './Telegram';
import { WhatsAppBody, WhatsAppPill } from './WhatsApp';

export type Channel = 'app' | 'telegram' | 'slack' | 'whatsapp';
export const CHANNELS: readonly Channel[] = ['app', 'telegram', 'slack', 'whatsapp'];
type ChatChannel = Exclude<Channel, 'app'>;
const CHATS: readonly ChatChannel[] = ['telegram', 'slack', 'whatsapp'];

/** The row an address opens: its ?ch= when that names one, else none (the rail on a phone, Your app beside it). */
export function channelOf(ch: string | null): Channel | null {
  return (CHANNELS as readonly string[]).includes(ch || '') ? (ch as Channel) : null;
}

// the rows' icons: a prompt, then Telegram's, Slack's and WhatsApp's own logos
const IC = { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;
const ICONS: Record<Channel, ReactNode> = {
  app: <svg {...IC}><path d="M4 17l6-5-6-5M12 19h8" /></svg>,
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  telegram: <img src="/logos/telegram.svg" alt="" width={18} height={18} />,
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  slack: <img src="/logos/slack.svg" alt="" width={18} height={18} />,
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  whatsapp: <img src="/logos/whatsapp.svg" alt="" width={18} height={18} />,
};
const NAMES: Record<Channel, string> = { app: 'Your app', telegram: 'Telegram', slack: 'Slack', whatsapp: 'WhatsApp' };
const NONE: Record<ChatChannel, string> = { telegram: 'A Telegram bot', slack: 'A Slack app', whatsapp: 'A WhatsApp number' };

/** A chat row's line under its name, from the connection's state. */
function chatSub(c: Connection | null, none: string): string {
  if (!c) return none;
  if (c.status === 'connecting') return 'Connecting';
  if (c.status === 'paused') return `${c.bot_username} · Paused`;
  return c.status === 'error' ? `${c.bot_username} · Needs attention` : c.bot_username;
}

/** A row's state at its end: a built brick when it is connected, an empty one when it is not, named for a screen reader. */
function RowMark({ on, state }: { on: boolean; state: string }) {
  const html = useHtml(partIcon(on ? 'built' : 'empty', 'backend'));
  return <span className="pb-bk" role="img" aria-label={state} dangerouslySetInnerHTML={html} />;
}

export function PublishPage({ r, ch, onCh }: {
  r: SetupRow;
  /** the open row, from the address (null: none asked for) */
  ch: Channel | null;
  /** open a row (null: back to the rail) */
  onCh: (c: Channel | null) => void;
}) {
  const t = useConnections(r.h.id);
  const cur = ch || 'app';
  const chats = CHATS.map((k) => {
    const c = t.of(k);
    const on = c?.status === 'active';
    const state: string | null = on ? 'Connected' : 'Not connected';
    return { k: k as Channel, sub: chatSub(c, NONE[k]), on, state };
  });
  // Your app: how it reaches it (the API), and no state, since none is read
  const rows = [{ k: 'app' as Channel, sub: 'API', on: false, state: null as string | null }, ...chats];
  const n = chats.filter((row) => row.on).length;

  return (
    <div className={`pb-split${ch ? ' show-d' : ''}`}>
      <aside className="pb-l" aria-label="Publish">
        <div className="lg-lbar pb-lbar"><h2>Publish</h2>{n ? <span className="pb-note">{n} connected</span> : null}</div>
        <div className="lg-rows pb-rows" role="tablist" aria-orientation="vertical" aria-label={`Where ${r.h.name} reaches people`}
          onKeyDown={(e) => tabKeys(e, CHANNELS, cur, onCh, { orientation: 'vertical' })}>
          {rows.map((row) => (
            <button key={row.k} type="button" role="tab" className={`pb-n${row.k === cur ? ' on' : ''}`} aria-selected={row.k === cur}
              tabIndex={row.k === cur ? 0 : -1} aria-controls="pbMain" onClick={() => onCh(row.k)}>
              <span className="pb-ic">{ICONS[row.k]}</span>
              <span className="pb-tx"><b>{NAMES[row.k]}</b><small>{row.sub}</small></span>
              {row.state ? <RowMark on={row.on} state={row.state} /> : <span className="pb-bk" aria-hidden="true" />}
            </button>
          ))}
        </div>
      </aside>
      <section className="pb-d" id="pbMain" role="tabpanel" aria-label={NAMES[cur]}>
        <div className="lg-bar pb-bar">
          <button type="button" className="pb-back" onClick={() => onCh(null)}>{BACK_IC}<span>Publish</span></button>
          <h2>{NAMES[cur]}</h2>
        </div>
        <div className="lg-scroll"><div className="pb-col">
          {cur === 'app' ? <AppChannel key={r.h.id} r={r} />
            : cur === 'telegram' ? (
            <>
              <div className="pb-hrow"><TelegramPill t={t} /></div>
              <TelegramBody harness={r.h.id} name={r.h.name} t={t} />
            </>
          ) : cur === 'slack' ? (
            <>
              <div className="pb-hrow"><SlackPill t={t} /></div>
              <SlackBody harness={r.h.id} name={r.h.name} t={t} />
            </>
          ) : (
            <>
              <div className="pb-hrow"><WhatsAppPill t={t} /></div>
              <WhatsAppBody harness={r.h.id} name={r.h.name} t={t} />
            </>
          )}
        </div></div>
      </section>
    </div>
  );
}

/** Your app: the Connect your app sheet's own steps, drawn inline. No pill: nothing read says it is connected. */
function AppChannel({ r }: { r: SetupRow }) {
  const c = useConnectSteps({ r, preId: 'pbCopySrc' });
  return (
    <>
      <p className="pb-ds">Your coding agent adds {r.h.name} to your app with an API key. This instance runs {c.runs} behind it, and every
        task your app sends shows in Tasks with its trace.{c.perUser ? ' It remembers each of your users separately, so your app names the user on every task.' : null}</p>
      {/* the sheet's step frame (.hand), so the steps read as they do there */}
      <div className="hand pb-hand"><ol className="hx pb-steps">{c.steps}</ol></div>
    </>
  );
}
