// Canonical artifact URL: /{harness}/{session}/workspace/{path}. Binary-safe passthrough so html/css/
// js/img/pdf preview inline with relative assets, always in the public artifact sandbox.
//
// Who it answers (#594):
//   - anyone, for a SHARED task: the gateway's same-shaped /w/ route, no credential of ours attached
//     (the unguessable session id is the lookup key, the gateway's fresh shared flag is the gate);
//   - signed in to a self-hosted box (its session cookie verifies, or its sign-in is switched off):
//     the gateway's signed-in read by path, /a/{session}/{path}, as the box's member, which is exactly
//     what /api/harness and /data/workspaces already give that cookie. A reply's link to its own file
//     opened "file not found" here unless the task was shared.
// The hosted console's sign-in is a bearer the browser holds, which a plain link cannot carry, so this
// address stays public-only there; the console opens a reply's file with the sign-in instead (Md).
//
// This handler checks the cookie itself: the self-hosted gate lets a path ending in .png or .css
// through without one (STATIC_ASSET in middleware.ts), and this route must not lean on it.
//
// It also refuses, before asking the gateway anything, an address whose harness, session or file
// segments are not plain names (lib/public-artifact-response plainSegments): fetch() resolves '..'
// in the URL it is given, so `/a/{sid}/../../v1/...` would have read another gateway route, with the
// box's key on the signed-in branch. The refusal is the gateway's own 404 for a missing file.
import type { NextRequest } from 'next/server';
import { LOCAL_MEMBER, LOCAL_ORG, SELF_HOSTED } from '@/lib/edition';
import { AUTH_DISABLED, SESSION_COOKIE, TRY_AGAIN, type SignedIn } from '@/lib/selfhost-auth';
import { consoleOpenTo } from '@/lib/selfhost-open';
import { signedIn } from '@/lib/selfhost-session';
import { notFoundResponse, plainSegments, publicShareResponseHeaders } from '@/lib/public-artifact-response';

export const dynamic = 'force-dynamic';

const GATEWAY = (process.env.HARNESS_GATEWAY_URL || 'https://api.harnessrouter.ai').replace(/\/$/, '');
const INTERNAL_KEY = process.env.HARNESS_INTERNAL_KEY || '';

async function memberOf(req: NextRequest): Promise<SignedIn> {
  if (!SELF_HOSTED || !INTERNAL_KEY) return 'no';
  if (AUTH_DISABLED) return consoleOpenTo(req) === 'yes' ? 'yes' : 'no';
  return signedIn(req.cookies?.get(SESSION_COOKIE)?.value);
}

export async function GET(req: NextRequest,
  ctx: { params: Promise<{ harness: string; sid: string; fpath: string[] }> }) {
  const { harness, sid, fpath } = await ctx.params;
  const file = fpath || [];
  if (!file.length || !plainSegments([harness, sid, ...file])) return notFoundResponse('file not found', true);
  const path = file.map(encodeURIComponent).join('/');
  const session = await memberOf(req);
  if (session === 'unknown') {
    return new Response(JSON.stringify({ detail: TRY_AGAIN }), {
      status: 503, headers: publicShareResponseHeaders(new Headers({ 'content-type': 'application/json', 'retry-after': '5' }), true),
    });
  }
  const member = session === 'yes';
  const target = member
    ? `${GATEWAY}/a/${encodeURIComponent(sid)}/${path}`
    : `${GATEWAY}/w/${encodeURIComponent(harness)}/${encodeURIComponent(sid)}/workspace/${path}`;
  // Nothing the browser sent is forwarded. The member's identity is the box's own, pinned here; the
  // public read carries no header of ours at all.
  const init: RequestInit = member
    ? { headers: { 'x-harness-internal': INTERNAL_KEY, 'x-harness-org': LOCAL_ORG, 'x-harness-member': LOCAL_MEMBER }, cache: 'no-store' }
    : { cache: 'no-store' };
  try {
    const res = await fetch(target, init);
    const out = publicShareResponseHeaders(res.headers, true);
    return new Response(res.body, { status: res.status, headers: out });
  } catch {
    return new Response(JSON.stringify({ detail: 'workspace upstream unreachable' }), {
      status: 502, headers: publicShareResponseHeaders(new Headers({ 'content-type': 'application/json' }), true),
    });
  }
}
