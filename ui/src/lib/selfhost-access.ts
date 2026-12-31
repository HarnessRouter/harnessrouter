// Who may pass: the sign-in gate of a self-hosted instance, in one function. The middleware asks it for every address it
// sees, and /api/harness/ asks it itself, because it does not go through the middleware: Next hands a middleware a copy
// of the request's body, and gives the route behind it only that copy, which ends at 10 MB. Uploads were cut there.
//
// Edge-safe: the middleware runs without a filesystem.
import { NextResponse, type NextRequest } from 'next/server';
import { AUTH_DISABLED, SELF_HOSTED, SESSION_COOKIE, TRY_AGAIN, type SignedIn } from '@/lib/selfhost-auth';
import { SIGNED_IN_PATH } from '@/lib/selfhost-gate';
import { NOT_OPEN, consoleOpenTo } from '@/lib/selfhost-open';
import { relayContentSecurityPolicy } from '@/lib/public-artifact-response';

// Static assets shipped IN the image: brand marks, icons, fonts. They are public by
// construction — baked into a published container and containing no user data — so gating them
// protects nothing and breaks the login page, which needs its own logo before anyone can sign in.
const STATIC_ASSET = /\.(svg|png|jpe?g|gif|webp|avif|ico|woff2?|ttf|otf|css|js|map)$/i;

/** An API call authenticating with a user-minted key (Authorization: Bearer sk-hr-…).
 *  The GATEWAY is the authority on those keys — it resolves the org from the key and answers
 *  401 itself when the key is bad — but this gate ran first and rejected every bearer-only
 *  request on the cookie check alone, which made the keys the console's own Keys page mints
 *  unusable on self-host (and made the UHP conformance suite, which authenticates exactly
 *  this way, unrunnable). Only the API proxy is opened, and only for a bearer in the key's
 *  own format: pages and everything else stay cookie-gated. */
export function isApiKeyCall(req: NextRequest, path: string): boolean {
  if (!path.startsWith('/api/harness/')) return false;
  // ANY bearer, not just well-formed keys: an invalid credential must get the gateway's own
  // 401 (error.type authentication_error, UHP-Version header) — the shape UHP check A-02
  // requires — not this gate's sign-in JSON. The proxy attaches internal trust only for
  // cookie-authenticated callers, so a bearer-only request stands or falls on its key alone.
  return (req.headers.get('authorization') || '').toLowerCase().startsWith('bearer ');
}

/** Reachable without a session: the login page, the endpoints it posts to, and static assets.
 *  Everything else is an allow-list miss, so a route added later is gated by default. */
function isPublic(path: string): boolean {
  return path === '/login'
    || path === '/api/selfhost/login'
    || path === '/api/selfhost/logout'
    // what the middleware asks about a cookie (lib/selfhost-gate.ts); it answers for the caller's own cookie alone
    || path === SIGNED_IN_PATH
    // UHP discovery is unauthenticated BY SPEC (D-02): a client must be able to learn whether
    // this is a UHP server before deciding what credential to present. The document is version
    // metadata — no user data.
    || path === '/api/harness/v1/uhp'
    || path === '/api/harness/v1/openapi.json'
    // A shared task is FOR people without an account: the link is the credential. The page and
    // the data it fetches are public; what they reveal is decided by the gateway, which answers
    // only for a token whose owner has sharing switched on, and with nothing but that session.
    || path.startsWith('/share/')
    || path.startsWith('/api/share/')
    // The same share surface through the API base: a share object's `url` is relative to the
    // base the client already uses, so a conformance client on /api/harness resolves it to
    // /api/harness/share/{token} — the gateway's own public share routes, relayed. The token is
    // the credential there exactly as it is on /share/ and /api/share/ above.
    || path.startsWith('/api/harness/share/')
    // A chat app's webhooks (Telegram, Slack, WhatsApp) come from that platform, which has no session here. The
    // gateway checks each one itself: Telegram's secret token header, Slack's and Meta's signatures over the raw
    // body, and WhatsApp's verify token on its GET. The proxy forwards them without trust headers and with the
    // body byte for byte, so a call that fails its platform's check is refused there. Only this prefix is opened.
    || path.startsWith('/api/harness/v1/tag/hooks/')
    || path.startsWith('/_next/')
    // An /api path is never a static asset, whatever it ends with. Neither is /data — those are
    // files a TASK produced, and agents write .png, .svg, .css and .js routinely. Matching those
    // by extension would hand a user's own artifacts to anyone who could guess the path.
    || (!path.startsWith('/api/') && !path.startsWith('/data/') && STATIC_ASSET.test(path));
}

/** A video model fetching the starting picture of a render it was just asked for (Seedance takes that picture
 *  only as a link, docs/video-models.md). The vendor has no session here and sends no key. The link is the
 *  credential: the gateway made it for that one render, signed and encrypted, it names one copy of one picture
 *  and it dies after 30 minutes, and the gateway answers nothing for a token it did not make. Without this the
 *  gate answers the vendor 401 and no self-hosted instance can start such a clip. Reading only: GET and HEAD. */
function isMediaInput(method: string, path: string): boolean {
  return (method === 'GET' || method === 'HEAD') && path.startsWith('/api/harness/v1/media-input/');
}

/** The answer for a request that may not pass, or null for one that may. */
export async function refusal(req: NextRequest, signedIn: (cookie: string | undefined) => Promise<SignedIn>): Promise<NextResponse | null> {
  const { pathname, search } = req.nextUrl;
  // Hosted has its own login; this gate exists only for the self-hosted image.
  if (!SELF_HOSTED) return null;

  if (isPublic(pathname)) return null;
  if (isMediaInput(req.method, pathname)) return null;
  if (isApiKeyCall(req, pathname)) return null;
  if (AUTH_DISABLED) {
    const open = consoleOpenTo(req);
    return open === 'yes' ? null : say(pathname, 403, NOT_OPEN[open]);
  }
  const state = await signedIn(req.cookies.get(SESSION_COOKIE)?.value);
  if (state === 'yes') return null;
  if (state === 'unknown') return tryAgain(pathname);

  // An API call gets a status it can act on; a page gets sent to the form. Redirecting an API
  // call to HTML would make every fetch look like it succeeded and return a login page as data.
  if (pathname.startsWith('/api/')) {
    return new NextResponse(JSON.stringify({ detail: 'Sign in to continue.' }), {
      status: 401,
      headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
    });
  }
  const to = req.nextUrl.clone();
  to.pathname = '/login';
  // Come back to where they were headed, path only — an absolute URL here would let a crafted
  // link bounce someone off this instance after they authenticate.
  to.search = pathname === '/' ? '' : `?next=${encodeURIComponent(pathname + search)}`;
  return NextResponse.redirect(to);
}

/** The sign-in could not be checked just now. The cookie stays, so the same request works once it can be. */
const tryAgain = (path: string) => say(path, 503, TRY_AGAIN, { 'retry-after': '5' });

/** One of our own sentences: as JSON to a call, as a small page to a person. */
function say(path: string, status: number, words: string, more: Record<string, string> = {}): NextResponse {
  const headers = { 'cache-control': 'no-store', ...more,
    'x-content-type-options': 'nosniff',   // these two as on every answer of the relays, which next.config.ts leaves out
    'content-security-policy': relayContentSecurityPolicy(null, 'application/json') };
  if (path.startsWith('/api/')) return NextResponse.json({ detail: words }, { status, headers });
  return new NextResponse(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta name="color-scheme" content="light dark"><title>HarnessRouter</title><p style="font:16px system-ui;text-align:center;margin:20vh 24px">${words}</p>`,
    { status, headers: { ...headers, 'content-type': 'text/html; charset=utf-8' } });
}
