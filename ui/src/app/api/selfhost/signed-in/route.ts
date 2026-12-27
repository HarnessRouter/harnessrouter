// Whether the cookie on this request is signed in: what the middleware asks (selfhost-gate.ts). It lets this route
// through unasked, or it would ask itself. It says nothing but the state of the caller's own cookie.
import type { NextRequest } from 'next/server';
import { SESSION_COOKIE } from '@/lib/selfhost-auth';
import { signedIn } from '@/lib/selfhost-session';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(req: NextRequest) {
  return Response.json({ state: await signedIn(req.cookies.get(SESSION_COOKIE)?.value) }, { headers: { 'cache-control': 'no-store' } });
}
