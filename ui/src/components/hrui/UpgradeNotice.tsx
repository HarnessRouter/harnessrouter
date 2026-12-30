'use client';
// The version this instance runs. A newer one that is out gets a bar above every page, and the command that upgrades.
// Closing the bar puts it away until the version after that one; the account menu always says which version runs.
import { useEffect, useRef, useState } from 'react';
import { Ic } from './icons';
import { Sheet, SheetTop } from './Sheet';

export interface Versions { current: string; latest: string | null; newer: boolean }

const CLOSED = 'hr.upgrade.closed';

/** The self-hosting guide's own commands: the new image, then the same container again on the same volume. */
export const UPGRADE = `docker pull harnessrouter/harnessrouter
docker stop harnessrouter
docker rm harnessrouter
docker run -d --name harnessrouter \\
  -p 127.0.0.1:3000:3000 \\
  -v harnessrouter:/data \\
  harnessrouter/harnessrouter`;

function closedFor(): string | null {
  try { return localStorage.getItem(CLOSED); } catch { return null; }
}

export function useVersions(): Versions | null {
  const [v, setV] = useState<Versions | null>(null);
  useEffect(() => {
    let alive = true;
    fetch('/api/release-version', { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive && d?.current) setV(d); })
      .catch(() => {});
    return () => { alive = false; };
  }, []);
  return v;
}

export function UpgradeBar({ versions, onUpgrade }: { versions: Versions | null; onUpgrade: () => void }) {
  const [closed, setClosed] = useState<string | null>(null);
  if (!versions?.newer || !versions.latest || [closed, closedFor()].includes(versions.latest)) return null;
  const { latest, current } = versions;
  const close = () => {
    try { localStorage.setItem(CLOSED, latest); } catch { /* put away for this visit only */ }
    setClosed(latest);
  };
  return (
    <div className="up-bar" role="status">
      <p><b>HarnessRouter {latest} is available</b> <span>You have {current}</span></p>
      <button type="button" className="btn primary small" onClick={onUpgrade}>Upgrade</button>
      <button type="button" className="icon-btn" aria-label="Close" onClick={close}>{Ic.x}</button>
    </div>
  );
}

/** The account menu's last line: the version that runs, and beside it Latest or the newer one, which opens the command. */
export function VersionRow({ versions, onUpgrade }: { versions: Versions | null; onUpgrade: () => void }) {
  if (!versions) return null;
  const { current, latest, newer } = versions;
  if (newer) {
    return (
      <button type="button" className="me-row up-row" role="menuitem" onClick={onUpgrade}>
        Version {current}<span className="up-new">Upgrade to {latest}</span>
      </button>
    );
  }
  return <div className="me-row up-row" role="presentation">Version {current}{latest === current ? <span>Latest</span> : null}</div>;
}

export function UpgradeSheet({ version, onClose }: { version: string; onClose: () => void }) {
  const go = useRef<HTMLButtonElement | null>(null);
  const pre = useRef<HTMLPreElement | null>(null);
  const [copy, setCopy] = useState<'' | 'done' | 'failed'>('');
  const onCopy = async () => {
    try { await navigator.clipboard.writeText(UPGRADE); setCopy('done'); } catch {
      // no clipboard here (a console on plain http): select the command, for the keyboard
      if (pre.current) window.getSelection()?.selectAllChildren(pre.current);
      setCopy('failed');
    }
  };
  return (
    <Sheet onClose={onClose} labelledBy="upH" describedBy="upP" className="up-sheet" initialFocus={go}>
      <SheetTop id="upH" title={`Upgrade to ${version}`} onClose={onClose} />
      <p className="del-p" id="upP">Your data is kept. If you started HarnessRouter with other options, use the same ones here.</p>
      <div className="code"><pre ref={pre}>{UPGRADE}</pre></div>
      <div className="del-act">
        {copy === 'failed' ? <span className="up-sel" role="status">Selected. Press Cmd or Ctrl + C.</span> : null}
        <button ref={go} type="button" className="btn primary" onClick={onCopy}>{copy === 'done' ? 'Copied' : 'Copy'}</button>
      </div>
    </Sheet>
  );
}
