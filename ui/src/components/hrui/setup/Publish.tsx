'use client';
// The setup page's Publish tab (as the hosted console's setup page draws it): every way this setup reaches people in
// a chat app, one row each in the rail where Settings has its layers, the open one beside it. Telegram: the bot
// (Telegram.tsx). Slack: the app (Slack.tsx). WhatsApp: the team's number (WhatsApp.tsx). The rows read this setup's
// connections once (Connection.tsx's useConnections). Only rows with a server behind them are drawn: a row that leads
// nowhere is not drawn.
//
// The address carries the open row (?tab=publish&ch=telegram|slack|whatsapp). At 860 px and under the rail and the
// open row take turns, as the task list and the open task do: a row opens it, its bar's back returns to the rail.
import type { ReactNode } from 'react';
import { partIcon } from '../bricks';
import { useHtml } from '../Markup';
import { tabKeys } from '../tabKeys';
import type { SetupRow } from '../setups';
import { BACK_IC } from './parts';
import { useConnections } from './Connection';
import type { Connection } from '@/lib/tag';
import { SlackBody, SlackPill } from './Slack';
import { TelegramBody, TelegramPill } from './Telegram';
import { WhatsAppBody, WhatsAppPill } from './WhatsApp';

export type Channel = 'telegram' | 'slack' | 'whatsapp';
export const CHANNELS: readonly Channel[] = ['telegram', 'slack', 'whatsapp'];

/** The row an address opens: its ?ch= when that names one, else none (the rail on a phone, Telegram beside it). */
export function channelOf(ch: string | null): Channel | null {
  return (CHANNELS as readonly string[]).includes(ch || '') ? (ch as Channel) : null;
}

// the rows' icons: Telegram's, Slack's and WhatsApp's own logos
const ICONS: Record<Channel, ReactNode> = {
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  telegram: <img src="/logos/telegram.svg" alt="" width={18} height={18} />,
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  slack: <img src="/logos/slack.svg" alt="" width={18} height={18} />,
  // eslint-disable-next-line @next/next/no-img-element -- a static brand mark
  whatsapp: <img src="/logos/whatsapp.svg" alt="" width={18} height={18} />,
};
const NAMES: Record<Channel, string> = { telegram: 'Telegram', slack: 'Slack', whatsapp: 'WhatsApp' };
const NONE: Record<Channel, string> = { telegram: 'A Telegram bot', slack: 'A Slack app', whatsapp: 'A WhatsApp number' };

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
  const cur = ch || 'telegram';
  const rows = CHANNELS.map((k) => {
    const c = t.of(k);
    const on = c?.status === 'active';
    return { k, sub: chatSub(c, NONE[k]), on, state: on ? 'Connected' : 'Not connected' };
  });
  const n = rows.filter((row) => row.on).length;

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
              <RowMark on={row.on} state={row.state} />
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
          {cur === 'telegram' ? (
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
