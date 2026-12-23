// Where a call's device connects, as a whole address. The gateway answers a path on the API's own address when this
// instance names none for calls (HR_REALTIME_HARNESS_PUBLIC_URL): it can't know what the console is reached at. The
// console can, for the request it is answering, so it completes the path there for an app that places a call with an API
// key. The console's own page keeps the path: it connects on the address it is open at, where its sign-in is. The
// address goes to the caller who sent that request and nowhere else: it is never kept, and never put into anything
// another person receives, since a caller can send any Host.

/** The one path the gateway answers instead of an address. */
const CONNECT_PATH = '/v1/realtime/connect';
const LOCAL = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::|$)/i;
const HOST = /^(?:\[[0-9a-f:.]{2,45}\]|[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)(?::[0-9]{1,5})?$/i;

/** The API's address as this request reached it, "" when the request doesn't say it plainly. https is only what the proxy
 *  in front says; plain http is believed on this machine alone, since a proxy that says nothing looks the same. */
function apiAddress(headers: Headers): string {
  const host = headers.get('host') || '';
  const scheme = (headers.get('x-forwarded-proto') ?? 'http').split(',')[0].trim().toLowerCase();
  if (host.length > 255 || !HOST.test(host) || (scheme !== 'https' && !(scheme === 'http' && LOCAL.test(host)))) return '';
  return `${scheme}://${host}/api/harness`;
}

/** The connect path on an API address, as a WebSocket's address; null when that isn't a plain http(s) address. */
function socketAddress(base: string): string | null {
  try {
    const u = new URL(`${base.replace(/\/+$/, '')}${CONNECT_PATH}`);
    if ((u.protocol !== 'https:' && u.protocol !== 'http:') || u.username || u.password || u.search || u.hash) return null;
    return u.toString().replace(/^http/, 'ws');
  } catch { return null; }
}

/** Whether this request places a call. */
export function placesCall(method: string, segs: readonly string[]): boolean {
  return method === 'POST' && segs.length === 5 && segs[0] === 'v1' && segs[1] === 'harnesses'
    && segs[3] === 'realtime' && segs[4] === 'sessions';
}

/** The placed call's answer with its connect address whole: on the address the operator set for the API
 *  (HARNESS_PUBLIC_BASE_URL), else on the one this request came in on. An address the gateway gave stays as it is, and
 *  the path stays where neither is known. */
export function withCallAddress(text: string, headers: Headers,
  configured = process.env.HARNESS_PUBLIC_BASE_URL || ''): string {
  let body: { connect?: { url?: unknown }; connect_url?: unknown } | null;
  try { body = JSON.parse(text); } catch { return text; }
  if (!body?.connect || body.connect.url !== CONNECT_PATH) return text;
  const base = configured || apiAddress(headers);
  const url = base && socketAddress(base);
  if (!url) return text;
  body.connect.url = url;
  if (body.connect_url === CONNECT_PATH) body.connect_url = url;
  return JSON.stringify(body);
}
