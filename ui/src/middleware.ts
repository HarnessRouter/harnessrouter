// The gate for a self-hosted instance that anyone can reach, and the redirects for older addresses.
//
// Self-hosted has no accounts service, and on a machine only you can reach that is the right
// answer — a login would be ceremony with nothing behind it. The moment the box has a public URL
// that stops being true: the console creates harnesses, reads every task transcript, and runs an
// agent with your provider key. So exposure needs a gate, and the gate ships INSIDE the image
// rather than in whatever proxy happens to sit in front, because `docker run -p 3000:3000` on a
// cloud host must be safe by default and not by configuration.
//
// Middleware is the chokepoint deliberately: pages, static assets and any route added later all pass
// through here, so no individual handler can forget to check. One address does not, /api/harness/, whose
// bodies are files and must arrive whole: its route asks the same function (lib/selfhost-access.ts).
// selfhost-access.routes.test.ts lists every route that takes a body, and which of the two it is.
//
//   HR_AUTH_USER / HR_AUTH_PASSWORD   the initial credentials. Defaults are published in the
//                                     README, so an instance still running them is open to
//                                     anyone who read it. Change them here or on the profile
//                                     page, which stores them on the data volume and wins.
//   HR_AUTH_DISABLED=1                no sign-in. Only for a box nobody else can reach. A task still needs an API key
//                                     (lib/selfhost-open.ts).
import { NextResponse, type NextRequest } from 'next/server';
import { AUTH_DISABLED, SELF_HOSTED, SESSION_COOKIE } from '@/lib/selfhost-auth';
import { isApiKeyCall, refusal } from '@/lib/selfhost-access';
import { askSignedIn } from '@/lib/selfhost-gate';
import { consoleOpenTo } from '@/lib/selfhost-open';
import { movedTo } from '@/components/hrui/moved';

export async function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  if (SELF_HOSTED && (req.headers.get('upgrade') || '').toLowerCase() === 'websocket') {
    return carrySocket(req, pathname);
  }
  // An older console address is answered with its place in this console before any page loads, so
  // a bookmark or a link never shows an old page first. A redirect carries no data, so it comes
  // before the sign-in gate, which then applies to where it lands.
  const moved = movedTo(pathname, req.nextUrl.searchParams);
  if (moved) {
    const to = req.nextUrl.clone();
    const [p, q] = moved.split('?');
    to.pathname = p;
    to.search = q ? `?${q}` : '';
    return NextResponse.redirect(to, 307);
  }

  const no = await refusal(req, askSignedIn);
  if (no) return no;

  // What goes on from here is a copy of the body that ends at MIDDLEWARE_BODY_MAX, so a longer one is refused and never
  // cut. The routes behind this take small JSON; the one that takes files does not come through here (config below).
  if (Number(req.headers.get('content-length') || 0) > MIDDLEWARE_BODY_MAX) {
    return NextResponse.json({ detail: 'That is too large to send here.' }, { status: 413, headers: { 'cache-control': 'no-store' } });
  }
  return NextResponse.next();
}

// A voice call's WebSocket is carried on the console's own port to the voice server beside it, so an instance needs no
// second port or address for calls. This one path only: the voice server's other routes are never reached from outside.
const CALL_PATH = '/api/harness/v1/realtime/connect';
const CALL_HEADERS = ['host', 'connection', 'upgrade', 'sec-websocket-key', 'sec-websocket-version', 'sec-websocket-extensions', 'sec-websocket-protocol'];

/** Where a WebSocket goes. A signed-in person's call goes on with its one-time token, which the voice server checks. Any
 *  other goes there with no token and is refused at once: an answer from here never reaches a WebSocket, whose connection
 *  would stay open until its client gave up. Neither takes the console's sign-in along, a cookie or a key. */
async function carrySocket(req: NextRequest, path: string): Promise<NextResponse> {
  const open = path === CALL_PATH
    && (isApiKeyCall(req, path) || (AUTH_DISABLED ? consoleOpenTo(req) === 'yes' : await askSignedIn(req.cookies.get(SESSION_COOKIE)?.value) === 'yes'));
  const to = new URL(`http://127.0.0.1:${Number(process.env.HR_REALTIME_HARNESS_PORT) || 8790}/v1/realtime/connect`);
  const token = req.nextUrl.searchParams.get('token');
  if (open && token) to.searchParams.set('token', token);
  const headers = new Headers();
  for (const k of CALL_HEADERS) { const v = req.headers.get(k); if (v) headers.set(k, v); }
  return NextResponse.rewrite(to, { request: { headers } });
}

/** Next's own most for the copy it makes of a body (experimental.middlewareClientMaxBodySize, not set here). */
const MIDDLEWARE_BODY_MAX = 10 * 1024 * 1024;

export const config = {
  // Everything but Next's own files and /api/harness/ (above). An address there with a '.' or '..' step, in any spelling,
  // could mean another place, so it comes through here.
  matcher: ['/((?!_next/static|_next/image|favicon.ico|api/harness/(?!(?:.*(?:/|\\\\|%2[fF]|%5[cC]))?(?:\\.|%2[eE]){1,2}(?:/|\\\\|%2[fF]|%5[cC]|$))).*)',
    // A WebSocket to those paths too: it is refused as any other is, and not left open. A WebSocket's own handshake and
    // nothing else: a client that only offers another protocol (curl --http2 names h2c) sends an ordinary request, with
    // a body, which must not come through here.
    { source: '/(.*)', has: [{ type: 'header', key: 'upgrade', value: '[Ww][Ee][Bb][Ss][Oo][Cc][Kk][Ee][Tt]' },
      { type: 'header', key: 'connection', value: '.*[Uu][Pp][Gg][Rr][Aa][Dd][Ee].*' }] }],
};
