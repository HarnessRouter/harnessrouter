// Who has the console's rights on an instance whose sign-in is switched off (HR_AUTH_DISABLED=1): a person's request from
// outside the container, at an address that is this console's. A task works with its own rights and an API key, never with
// the console's. Every place that lets a request in because sign-in is off asks this one function
// (selfhost-open.places.test.ts lists them).
//
// Edge-safe: the middleware runs without a filesystem. docker/console-peer.cjs says where a connection came from.
type Asked = { method: string; headers: Pick<Headers, 'get'> };
export type Open = 'yes' | 'inside' | 'host' | 'origin';

const PEER = 'x-hr-peer';
const IPV4 = /^\d{1,3}(\.\d{1,3}){3}$/;
const said = new Set<string>();

/** The names the owner set, comma separated and without a port: HR_CONSOLE_HOSTS=console.example.com */
const named = () => (process.env.HR_CONSOLE_HOSTS || '').toLowerCase().split(',').map((n) => n.trim()).filter(Boolean);

function hostname(host: string): string {
  try { return new URL(`http://${host}`).hostname.toLowerCase(); } catch { return ''; }
}

function ours(name: string): boolean {
  return name === 'localhost' || name.endsWith('.localhost') || IPV4.test(name) || name.startsWith('[') || named().includes(name);
}

/** 'yes', or why not. */
export function consoleOpenTo(req: Asked): Open {
  const word = process.env.HR_PEER_WORD || '';
  // Only the image's start script makes the word; a development server has none and no tasks beside it.
  if (word ? req.headers.get(PEER) !== `${word}:outside` : process.env.NODE_ENV === 'production') return 'inside';
  const host = (req.headers.get('host') || '').toLowerCase();
  const name = hostname(host);
  if (!name || !ours(name)) { say(name); return 'host'; }
  const reads = (req.method === 'GET' || req.method === 'HEAD') && (req.headers.get('upgrade') || '').toLowerCase() !== 'websocket';
  const origin = req.headers.get('origin');
  // A browser names the page a change comes from, on every change. A program that is no browser names none.
  if (reads || origin === null) return 'yes';
  let from: URL;
  try { from = new URL(origin); } catch { return 'origin'; }
  return from.host.toLowerCase() === host || named().includes(from.hostname.toLowerCase()) ? 'yes' : 'origin';
}

export const NOT_OPEN: Record<Exclude<Open, 'yes'>, string> = {
  inside: 'Use an API key for this.',
  host: 'This console does not answer at this name yet. Add the name to HR_CONSOLE_HOSTS and start the console again, or open it at its IP address.',
  origin: 'This change came from another page.',
};

function say(name: string): void {
  const n = name.replace(/[^a-z0-9.-]/g, '').slice(0, 100) || '(none)';
  if (said.has(n) || said.size >= 20) return;
  said.add(n);
  console.warn(`[harnessrouter] not answered at the name ${n}: sign-in is off, so the console answers at localhost, at an IP address and at the names in HR_CONSOLE_HOSTS`);
}
