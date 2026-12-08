'use client';
// The Next card at the end of a new setup's first test (Richard, 2026-10-19: the "nx2" design; the three
// ways, Vivian, 2026-12-04; ported from the hosted console, PR #421): once that test has finished and no task has come from an app yet, it shows
// what comes next, which is choosing how the setup reaches people. The picture is the chooser: at the left
// the two ways an interface can be (a coding agent or CLI builds it, or a chat app), each a row to
// pick; their wires run into one, One API, and on to the setup at the right: the setup as its agent, a figure made
// of its own bricks standing on HarnessRouter's (start/Fig3D; where a browser cannot draw it, the setup's own brick tower), by its own name. Without a tower
// to draw it from, one built brick stands for it. The wire of the way under the pointer is the lit one. Each row is its own button: what a way takes is said where it
// opens, so nothing is repeated under the picture (Vivian, 12-04). Each way is one that exists:
//   Coding agent / CLI   the setup page's Connect your app sheet (SET_UP_APP_EVENT, heard where the page's Agent
//                  stack bricks are, settingsModel.useBrickNav), the way the card opens on.
//   WhatsApp / iMessage   a QR code each (Vivian, 12-04): scan one, message the setup in that app. No API is
//                  part of this way, so its wire reads QR code where the other reads One API. Its button
//                  opens the codes in a sheet of their own, a tab per app (QrSheet), where a code has room
//                  to be scanned. Not drawn until the service can make those codes (OFFERED, below).
// A way with nowhere to lead is not drawn.
import { Fragment, useState } from 'react';
import { Iso } from '../Iso';
import { QrSheet } from './QrSheet';
import { Fig3D, figKind } from './Fig3D';
import { isoSvg, type Tower } from '../tower';

/** Fired on window to open the setup page's Connect your app sheet. */
export const SET_UP_APP_EVENT = 'hrui:set-up-app';

// The design's brick: the same art system as the bricks elsewhere (bricks.tsx partIcon, tower.ts),
// its classes and states, but four studs on a square brick at 96 x 71, which partIcon (one large stud)
// does not draw. Each stud: its centre, its side's left and top, and its shine.
const STUDS: [number, number, number, number, number, number][] = [
  [0, 0.1, -6.4, -4.1, -2.5, -4.8], [22.5, 13.1, 16.1, 8.9, 20.1, 8.2],
  [-22.5, 13.1, -28.9, 8.9, -25, 8.2], [0, 26.1, -6.4, 21.9, -2.5, 21.2],
];

function Brick({ state }: { state: 'next' | 'built' }) {
  return (
    <svg className="iso nx-b" viewBox="0 0 96 71" width="96" height="71" aria-hidden="true" focusable="false">
      <g transform="translate(48,15.9)">
        <g className={`bk ${state}`}>
          <polygon className="t" points="0,-12.9 45,13.1 0,39.1 -45,13.1" />
          <polygon className="l" points="-45,26 0,52 0,39.1 -45,13.1" />
          <polygon className="r" points="45,26 0,52 0,39.1 45,13.1" />
          <polyline className="hl" points="-44.4,13.5 0,39.1 44.4,13.5" />
          {STUDS.map(([cx, cy, x, top, hx, hy]) => (
            <Fragment key={`${cx},${cy}`}>
              <ellipse className="sd" cx={cx} cy={cy} rx="6.4" ry="3.8" />
              <rect className="sd" x={x} y={top} width="12.8" height="4.2" />
              <ellipse className="su" cx={cx} cy={top} rx="6.4" ry="3.8" />
              <ellipse className="sh" cx={hx} cy={hy} rx="2.1" ry="1" />
            </Fragment>
          ))}
        </g>
      </g>
    </svg>
  );
}

type WayKey = 'code' | 'whatsapp';
/** A way: its row, one line under its name. The row is the button, with no word on it: what a way takes is said
 *  where it opens (Vivian, 12-04: less is more; the card should take little of the conversation's room). */
interface Way { k: WayKey; name: string; line: string; marks: string[] }

// a plain speech bubble for iMessage beside WhatsApp's own mark: there is no mark of its own in public/logos
const CHAT_MARK = (
  <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 20l1.2-5.1A8.4 8.4 0 1 1 21 11.5Z" />
  </svg>
);

/** The ways, in the order they are offered. `marks`: each service's own mark (public/logos). */
export const WAYS: Way[] = [
  { k: 'code', name: 'Coding agent / CLI', line: 'Your coding agent builds your app', marks: ['/logos/claude.png', '/logos/codex.png', '/logos/cursor.svg'] },
  { k: 'whatsapp', name: 'WhatsApp / iMessage', line: 'Scan a QR code. No code.', marks: ['/logos/whatsapp.svg'] },
];

/** The ways drawn now. A way with nowhere real to lead is not drawn: WhatsApp / iMessage waits for its QR codes,
 *  which the service cannot make yet (docs/technical/harness-tag/whatsapp-phase1.md: QR pairing was never built;
 *  iMessage has nothing at all), and a row that opened an empty code would promise what nobody can use (review of
 *  #421, 12-06: only real things). It joins this list the day a code can be read; its sheet (QrSheet) is ready. */
export const OFFERED: readonly WayKey[] = ['code'];

// The wires: one from each row's middle (a quarter and three quarters of the way down), curving into the one
// that goes on to the setup; one way alone runs straight. Stretched to the rows' height, their strokes kept at
// their own width.
const WIRES_OF: Record<number, string[]> = { 1: ['M0 50 L100 50'], 2: ['M0 25 C55 25 45 50 100 50', 'M0 75 C55 75 45 50 100 50'] };

export function NextBar({ id, name, tower, about = '' }: { id: string; name: string; tower?: Tower;
  /** what the setup is for, in its own words (its instructions): with its name, what kind of creature it is */
  about?: string }) {
  // the way under the pointer or the keyboard is the one whose wire is lit; before either, the first
  const ways = WAYS.filter((w) => OFFERED.includes(w.k));
  const wires = WIRES_OF[ways.length] || WIRES_OF[2];
  const [way, setWay] = useState<WayKey>('code');
  const at = Math.max(0, ways.findIndex((w) => w.k === way));
  const [codes, setCodes] = useState(false);
  const open = (k: WayKey) => {
    if (k === 'whatsapp') setCodes(true);
    else window.dispatchEvent(new CustomEvent(SET_UP_APP_EVENT, { detail: { id } }));
  };
  // The setup stands at the right end as its agent, not as its tower: the tower is the Agent stack beside the
  // page, and one of it is enough (Vivian, 12-04). PROTOTYPE: drawn in real 3D (Fig3D), the SVG figure kept for
  // where WebGL is not to be had. Standing, it is called an agent ("Tax prep agent"); a name that already says so
  // is left as it is
  const [flat, setFlat] = useState(false);
  const agentName = /\bagent$/i.test(name.trim()) ? name : `${name} agent`;
  // The picture's two ends and its wires are drawn for the eye; the sentence on the group says what they
  // show, and each row is a button that opens its way.
  return (
    <div className="bs-next nx2 nx3">
      <span className="bs-nk">Next</span>
      <h3 className="nx-t">Connect {name}</h3>
      <div className={`nx-pick${ways.length === 1 ? ' one' : ''}`} role="group"
        aria-label={`${ways.length === 1 ? 'One way to connect. It sends' : 'Two ways to connect. Each sends'} its tasks to ${name}, which runs them in HarnessRouter and sends the result back.`}>
        <div className="nx-ways">
          {ways.map((x) => (
            <button key={x.k} type="button" className={`nx-way${x.k === way ? ' on' : ''}`}
              onMouseEnter={() => setWay(x.k)} onFocus={() => setWay(x.k)} onClick={() => open(x.k)}>
              <span className="nx-mk" aria-hidden="true">
                {/* eslint-disable-next-line @next/next/no-img-element -- a static brand mark */}
                {x.marks.map((m) => <img key={m} src={m} alt="" />)}
                {x.k === 'whatsapp' ? CHAT_MARK : null}
              </span>
              <span className="nx-wt"><b>{x.name}</b><span>{x.line}</span></span>
              <svg className="nx-chev" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
              <i className="nx-dot" aria-hidden="true" />
            </button>
          ))}
        </div>
        <div className="nx-wires" aria-hidden="true">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" focusable="false">
            {wires.map((d, i) => (i === at ? null : <path key={d} d={d} />))}
            <path className="on" d={wires[at]} />
          </svg>
          <b className="nx-api">{way === 'whatsapp' ? 'QR code' : 'One API'}</b>
        </div>
        <div className="nx-end nx-setup">
          {tower ? (
            <div className="nx-tower fig">
              {flat ? <Iso svg={isoSvg(tower, 11, false)} /> : <Fig3D tower={tower} kind={figKind(`${name} ${about}`)} label={agentName} onFail={() => setFlat(true)} />}
            </div>
          ) : <div aria-hidden="true"><Brick state="built" /></div>}
          <b title={tower ? agentName : name} aria-hidden="true">{tower ? agentName : name}</b>
          {/* no line under its name: the note under the card says where it runs, and its base carries the logo (Vivian,
              12-04: the two said the same thing) */}
        </div>
      </div>
      {codes ? <QrSheet name={name} onClose={() => setCodes(false)} /> : null}
      {/* what connecting gives the person building: their users' tasks, each seen and traced here (Vivian, 2026-11-16) */}
      <p className="nx-note">Once connected, see and trace every task right here.</p>
    </div>
  );
}
