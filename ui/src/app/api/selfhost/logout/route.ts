// Sign out: end the session on the server, then clear its cookie. In that order: a cookie cleared here while its session
// went on would say "signed out" to the person and still be good in any copy of it.
import type { NextRequest } from 'next/server';
import { SESSION_COOKIE } from '@/lib/selfhost-auth';
import { endSession } from '@/lib/selfhost-session';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function POST(req: NextRequest) {
  try {
    await endSession(req.cookies.get(SESSION_COOKIE)?.value);
  } catch {
    return Response.json({ detail: "Logging out didn't work. Try again in a moment." }, { status: 503 });
  }
  const res = Response.json({ ok: true });
  const secure = req.nextUrl.protocol === 'https:' ? '; Secure' : '';
  res.headers.set('set-cookie',
    `${SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax${secure}`);
  return res;
}
