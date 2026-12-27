// The middleware's way to `signedIn` (selfhost-session.ts). The middleware runs without a filesystem, so it asks this
// same server's own route, which reads the list of signed-out sessions. (On the Node.js runtime it could read the list
// itself, but Next 15 then hands a route a request body it has already begun to read, and larger uploads fail.)
import { SESSION_COOKIE, cookieExpiry, type SignedIn } from './selfhost-auth';

export const SIGNED_IN_PATH = '/api/selfhost/signed-in';

const WAIT_MS = 5000;

/** Where this server listens, as docker/entrypoint.sh starts it: never an address from the request. */
function ownAddress(): string {
  const host = process.env.HOSTNAME || '';
  const all = !host || host === '0.0.0.0' || host === '::';
  return `http://${all ? '127.0.0.1' : host.includes(':') ? `[${host}]` : host}:${process.env.PORT || 3000}`;
}

/** Anything but a plain yes or no, no answer among them, is 'unknown'. */
export async function askSignedIn(token: string | undefined): Promise<SignedIn> {
  if (!token || !(await cookieExpiry(token))) return 'no';
  try {
    const r = await fetch(`${ownAddress()}${SIGNED_IN_PATH}`, {
      headers: { cookie: `${SESSION_COOKIE}=${token}` }, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(WAIT_MS),
    });
    const state = r.ok ? (await r.json() as { state?: unknown }).state : null;
    return state === 'yes' || state === 'no' ? state : 'unknown';
  } catch {
    return 'unknown';
  }
}
