'use client';
// Scan to connect (Vivian, 2026-12-04): the sheet the Next card's WhatsApp / iMessage way opens (NextBar). A QR
// code is read from a phone held up to the screen, so it gets a sheet of its own and room to be large, not a corner
// of the card. One tab per app, since each app has its own code: WhatsApp, iMessage. The codes are not built yet,
// so each tab draws the code's place empty and says so; a made-up code is never drawn. When a code can be read
// from the server, it goes in `.qr-box` and nothing else here moves.
import { useState } from 'react';
import { Sheet, SheetTop } from '../Sheet';
import { tabKeys } from '../tabKeys';

type App = 'whatsapp' | 'imessage';
const APPS: readonly App[] = ['whatsapp', 'imessage'];
const NAME: Record<App, string> = { whatsapp: 'WhatsApp', imessage: 'iMessage' };

// a plain speech bubble for iMessage: there is no mark of its own in public/logos
const CHAT_MARK = (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 20l1.2-5.1A8.4 8.4 0 1 1 21 11.5Z" />
  </svg>
);

export function QrSheet({ name, onClose }: { name: string; onClose: () => void }) {
  const [app, setApp] = useState<App>('whatsapp');
  const steps = ['Scan the code with your phone’s camera', `${NAME[app]} opens. Send a message`, 'It runs your agent there'];
  return (
    <Sheet onClose={onClose} labelledBy="qrh" className="qr-sheet" initialFocus="dialog">
      <SheetTop id="qrh" title={`Scan to connect ${name}`} sub="Each app has its own code. Pick the one you use." onClose={onClose} />
      <div className="tabs inline qr-tabs" role="tablist" aria-label="Chat app" onKeyDown={(e) => tabKeys(e, APPS, app, setApp)}>
        {APPS.map((k) => (
          <button key={k} type="button" role="tab" id={`qr-tab-${k}`} aria-controls="qr-panel" aria-selected={app === k} tabIndex={app === k ? 0 : -1}
            className={app === k ? 'on' : ''} onClick={() => setApp(k)}>
            {/* eslint-disable-next-line @next/next/no-img-element -- a static brand mark */}
            <span className="qr-mk" aria-hidden="true">{k === 'whatsapp' ? <img src="/logos/whatsapp.svg" alt="" width={18} height={18} /> : CHAT_MARK}</span>
            {NAME[k]}
          </button>
        ))}
      </div>
      <div className="qr-body" role="tabpanel" id="qr-panel" aria-labelledby={`qr-tab-${app}`}>
        <div className="qr-box" role="img" aria-label={`The ${NAME[app]} QR code is not available yet`}>
          <span aria-hidden="true">The {NAME[app]} QR code is not available yet</span>
        </div>
        <ol className="qr-steps">
          {steps.map((t, i) => <li key={t}><i aria-hidden="true">{i + 1}</i>{t}</li>)}
        </ol>
      </div>
      <div className="qr-foot"><button type="button" className="btn small line" onClick={onClose}>Close</button></div>
    </Sheet>
  );
}
