'use client';
// MCP (the account menu): one address that an MCP client (Claude Code, Codex, Grok Build or any other) uses to work with this
// whole instance, with a tab of steps for each client. It is drawn as the hosted console draws one harness's own MCP page:
// a tab per client with its mark, numbered steps, each command or config in the copy block with Copy under it.
//
// The key is an ordinary API key of this workspace (start/keys: the API Key page's own create call), made only by a click.
// Its secret is on screen, and filled into the steps, only while this page is open; the steps say `<your key>` otherwise.
// Renaming, rotating and revoking a key stay on the API Key page.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useWorkspace } from '@/lib/workspace';
import { Ic } from '../icons';
import { Skel, SkLine } from '../Skel';
import { HxStep } from '../start/Steps';
import { copyFrom } from '../start/copy';
import { freeName } from '../start/KeyStep';
import { keyMask, useWsKeys } from '../start/keys';
import { tabKeys } from '../tabKeys';
import {
  CLIENT_LOGOS, CLIENT_NAMES, CLIENTS, KEY_HOLE, SERVER, addressAt, authHeader, claudeCommand, codexConfig, codexExport,
  cursorConfig, reachOf, type Client,
} from './clients';

/** The name a key made here starts from, before -2, -3. */
const KEY_BASE = 'mcp';

/** `key`: the step that puts the key into a config, where the key itself is made and shown. */
interface Step { title: string; text: ReactNode; code?: { label: string; text: string }; key?: boolean }

function stepsFor(c: Client, url: string, key: string): Step[] {
  const use = (who: string): Step => ({ title: 'Try it', text: <>Ask {who} which tools <b>{SERVER}</b> has.</> });
  switch (c) {
    case 'claude-code': return [
      { title: 'Add it in your terminal', text: 'Run this once. It adds HarnessRouter to Claude Code for all your projects.', key: true,
        code: { label: 'command', text: claudeCommand(url, key) } },
      use('Claude Code'),
    ];
    case 'codex': return [
      { title: 'Save your key', text: <>Add this line to your shell profile (<code>~/.zshrc</code> or <code>~/.bashrc</code>), then open a new terminal.</>, key: true,
        code: { label: 'line', text: codexExport(key) } },
      { title: 'Add the server', text: <>Add this to <code>~/.codex/config.toml</code>.</>, code: { label: 'config', text: codexConfig(url) } },
      { title: 'Try it', text: <>Restart Codex, then ask it which tools <b>{SERVER}</b> has.</> },
    ];
    case 'cursor': return [
      { title: 'Open the MCP settings', text: <>In Grok Build, open <b>Customize</b> in the sidebar and choose <b>New MCP Server</b>. In a version still named Cursor, open <b>Settings › Tools &amp; MCP</b> and add a custom server. Both open <code>~/.cursor/mcp.json</code>.</> },
      { title: 'Add the server', text: <>Add this to <code>mcp.json</code>. If the file already lists servers, add only the <code>{SERVER}</code> part.</>, key: true,
        code: { label: 'config', text: cursorConfig(url, key) } },
      use('it'),
    ];
    case 'other': return [
      { title: 'Add the address', text: 'Add this address as a remote MCP server (Streamable HTTP).', code: { label: 'address', text: url } },
      { title: 'Add your key', text: 'Send this header with every request.', key: true, code: { label: 'header', text: authHeader(key) } },
    ];
  }
}

/** A command, config or address with Copy under it. It can carry the key, so it stays out of session replay. */
function Snippet({ label, text }: { label: string; text: string }) {
  const pre = useRef<HTMLPreElement | null>(null);
  return (
    <div className="code-wrap mp-code">
      <div className="code"><pre ref={pre} className="ph-no-capture">{text}</pre></div>
      <div className="code-bar">
        <button type="button" className="btn small" aria-label={`Copy ${label}`} onClick={() => void copyFrom(text, pre.current)}>Copy</button>
      </div>
    </div>
  );
}

export function McpPage() {
  const { current, defaultId } = useWorkspace();
  const k = useWsKeys();
  const [tab, setTab] = useState<Client>('claude-code');
  // the address is the one the browser is at, so it is known only once the page runs there
  const [origin, setOrigin] = useState('');
  useEffect(() => { setOrigin(window.location.origin); }, []);
  // the key made on this page: its secret, and the workspace it was made in
  const [fresh, setFresh] = useState<{ name: string; secret: string; ws: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [why, setWhy] = useState('');
  const secretRef = useRef<HTMLElement | null>(null);

  const made = fresh && fresh.ws === current.id ? fresh : null;
  const url = origin ? addressAt(origin) : '';
  const reach = origin ? reachOf(origin) : 'ok';
  const everywhere = !current.id || current.id === defaultId;

  const create = async () => {
    setWhy('');
    const name = freeName(KEY_BASE, k.keys);
    const r = await k.create(name, 'mcp', setWhy);
    if (r) { setFresh({ name, secret: r.secret, ws: current.id }); setCopied(false); }
  };

  const keyBox = (
    <div className="mp-keybox">
      {made ? (
        <div className="reveal mp-reveal">
          <b>Shown once. Store it now if you need it again.</b>
          {/* ph-no-capture: the secret stays out of session replay */}
          <code className="ph-no-capture" ref={secretRef}>{made.secret}</code>
          <button type="button" className={`btn small ${copied ? 'kb-done' : 'primary'}`}
            onClick={() => void copyFrom(made.secret, secretRef.current, 'Key copied').then((ok) => { if (ok) setCopied(true); })}>{copied ? 'Copied' : 'Copy key'}</button>
        </div>
      ) : k.error ? (
        // which names are taken is not known, so no key is made under a guessed one
        <p className="kb-why" role="alert">Your keys could not be read just now.{' '}
          <button type="button" className="link-q inl" onClick={k.retry}>Try again</button></p>
      ) : k.keys === null ? (
        <Skel label="Loading your keys"><SkLine h={14} w="40%" /></Skel>
      ) : (
        <button type="button" className="btn small primary" disabled={k.busy} onClick={() => void create()}>{k.busy ? 'Creating' : 'Create key'}</button>
      )}
      {why ? <p className="kb-why" role="alert">{why}</p> : null}
      <p className="set-hint mp-fill">
        {made
          ? <>Your new key <b>{made.name}</b> <span className="mono">{keyMask(made.secret.slice(-4))}</span> is filled in below while this page is open. Manage it under <Link className="link-q inl" href="/keys">API Key</Link>.</>
          : <>A new key reaches {everywhere ? 'every workspace' : <><b>{current.name}</b> only</>}.</>}
      </p>
    </div>
  );

  return (
    <div className="scroll">
      <div className="list-wrap lw-n">
        <div className="list-top">
          <div>
            <h1>MCP</h1>
            <p className="sub">Work with HarnessRouter from Claude Code, Codex, Grok Build (Cursor) or any other MCP client. One address covers the whole instance.</p>
          </div>
        </div>

        {url ? (
          <>
            <section aria-label="Address" className="mp-addr">
              <h2 className="mp-h">Address</h2>
              <Snippet label="MCP address" text={url} />
              {reach === 'local' ? <p className="set-hint mp-note">This address works on this computer only. To connect from another one, open the console at the address that computer uses, then copy it from here.</p> : null}
              {reach === 'plain' ? <p className="set-hint mp-note bad">This address isn’t encrypted, so others on the network could read your key. Serve the console over HTTPS before you use it outside a network you trust.</p> : null}
            </section>

            <h2 className="mp-h">Connect a client</h2>
            <div className="tabs inline mp-tabs" role="tablist" aria-label="MCP client" onKeyDown={(e) => tabKeys(e, CLIENTS, tab, setTab)}>
              {CLIENTS.map((c) => (
                <button key={c} type="button" role="tab" id={`mp-t-${c}`} aria-selected={c === tab} aria-controls="mp-panel" tabIndex={c === tab ? 0 : -1}
                  className={c === tab ? 'on' : ''} onClick={() => setTab(c)}>
                  {CLIENT_LOGOS[c] ? <img className="mp-logo" src={CLIENT_LOGOS[c]} alt="" width={18} height={18} /> : <span className="mp-logo mp-glyph" aria-hidden="true">{Ic.mcp}</span>}
                  {CLIENT_NAMES[c]}
                </button>
              ))}
            </div>
            <div id="mp-panel" role="tabpanel" aria-labelledby={`mp-t-${tab}`}>
              <ol className="hx pb-steps">
                {stepsFor(tab, url, made ? made.secret : KEY_HOLE).map((s, i) => (
                  <HxStep key={`${tab}-${i}`} n={i + 1} state="next" title={s.title}>
                    <p>{s.text}</p>
                    {s.key ? keyBox : null}
                    {s.code ? <Snippet label={s.code.label} text={s.code.text} /> : null}
                  </HxStep>
                ))}
              </ol>
            </div>
          </>
        ) : <Skel label="Loading"><SkLine h={44} w="100%" /></Skel>}
      </div>
    </div>
  );
}
