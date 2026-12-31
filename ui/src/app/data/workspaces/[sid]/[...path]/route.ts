// Serve a task's produced files by their workspace path:
//
//   /data/workspaces/<session-id>/deliverables/report.xlsx
//
// The file cards link by opaque file id, which is right for the console but useless anywhere else:
// you cannot paste it into a browser, drop it in a chat message, or point another tool at it. This
// route makes the path the agent actually wrote to the addressable name.
//
// It resolves the path through the gateway's own listing for that session rather than touching a
// filesystem, so a path cannot escape the session it names — `../` resolves to nothing, because
// nothing in the list matches it. There is no directory index either: an unknown path is a 404,
// not a browse.
//
// Authentication is the same gate as everything else. Self-hosted, the middleware has already
// checked the session cookie by the time this runs, so the BFF presents the internal key on its
// own (identical to /api/harness). Otherwise the caller's bearer is forwarded and the gateway
// decides — a request with no credentials gets no key and is refused there.
import { NextResponse, type NextRequest } from 'next/server';
import { LOCAL_MEMBER, LOCAL_ORG, SELF_HOSTED } from '@/lib/edition';
import { relayContentSecurityPolicy } from '@/lib/public-artifact-response';
import { oddSegment } from '@/lib/relay-path';
import { AUTH_DISABLED } from '@/lib/selfhost-auth';
import { consoleOpenTo } from '@/lib/selfhost-open';

// A header value is bytes, not text: `Headers.set` throws a TypeError the moment a filename
// carries a Chinese character or an emoji, and the download dies with it. RFC 6266 is the way
// out, and it is the same shape the gateway sends: an ASCII fallback every client can read,
// plus `filename*` with the real name percent-encoded. encodeURIComponent leaves ! ' ( ) * ~
// alone and RFC 5987 does not allow them unescaped, so those are escaped here too.
function contentDisposition(kind: 'inline' | 'attachment', filename: string): string {
  let name = (filename || '').split(/[\\/]/).pop()?.trim() || '';
  if (name === '' || name === '.' || name === '..') name = 'download';
  // One `_` per character, not per UTF-16 unit, so an emoji leaves one placeholder and the
  // fallback matches what the gateway sends for the same file.
  let ascii = name.replace(/[^\x20-\x7e]/gu, '_').replace(/["\\]/g, '').slice(0, 120);
  if (ascii.replace(/[\s.]/g, '') === '') ascii = 'download';
  const star = encodeURIComponent(name).replace(/[!'()*~]/g,
    (c) => '%' + c.charCodeAt(0).toString(16).toUpperCase());
  return `${kind}; filename="${ascii}"; filename*=UTF-8''${star}`;
}

export const dynamic = 'force-dynamic';

const GATEWAY = (process.env.HARNESS_GATEWAY_URL || 'https://api.harnessrouter.ai').replace(/\/$/, '');
const INTERNAL_KEY = process.env.HARNESS_INTERNAL_KEY || '';

function gwHeaders(req: NextRequest): Record<string, string> {
  const h: Record<string, string> = {};
  const auth = req.headers.get('authorization');
  if (auth) h['authorization'] = auth;
  // Behind the middleware, which lets /data/ through only for a signed-in person; with sign-in off it asks here as well.
  if (INTERNAL_KEY && (SELF_HOSTED ? !AUTH_DISABLED || consoleOpenTo(req) === 'yes' : auth)) h['x-harness-internal'] = INTERNAL_KEY;
  if (SELF_HOSTED) {
    h['x-harness-org'] = LOCAL_ORG;
    h['x-harness-member'] = LOCAL_MEMBER;
  } else {
    const org = req.headers.get('x-harness-org');
    if (org) h['x-harness-org'] = org;
    const member = req.headers.get('x-harness-member');
    if (member) h['x-harness-member'] = member;
  }
  return h;
}

interface SessionFile { id?: string; file_id?: string; path?: string; filename?: string; media_type?: string }

export async function GET(req: NextRequest, ctx: { params: Promise<{ sid: string; path: string[] }> }) {
  const { sid, path } = await ctx.params;
  // Next has already URL-decoded each segment; rejoin to the path the agent wrote.
  const wanted = (path || []).join('/');
  // The session id goes into the gateway URL below, where fetch() would resolve a '..' in it: every
  // segment is checked by the API proxy's rule (lib/relay-path), and a session id is a name, never a
  // path. A refusal is the same 404 as a file that is not there, before anything is fetched.
  if (!sid || !wanted || oddSegment(sid) || sid.includes('/') || (path || []).some(oddSegment)) {
    return new NextResponse('Not found', { status: 404 });
  }

  const headers = gwHeaders(req);
  const listed = await fetch(`${GATEWAY}/v1/sessions/${encodeURIComponent(sid)}/files`,
                             { headers, cache: 'no-store' });
  if (!listed.ok) {
    // Pass the gateway's verdict through rather than inventing one: 401/403 mean "sign in", 404
    // means the session is gone, and flattening them all to 404 hides which.
    return new NextResponse(listed.status === 404 ? 'Not found' : 'Not authorized',
                            { status: listed.status === 404 ? 404 : listed.status });
  }
  const doc = await listed.json().catch(() => null) as { files?: SessionFile[] } | null;
  const files = doc?.files || [];
  const hit = files.find((f) => f.path === wanted) || files.find((f) => f.filename === wanted);
  if (!hit) return new NextResponse('Not found', { status: 404 });

  const fid = hit.id || hit.file_id;
  const res = await fetch(
    `${GATEWAY}/v1/containers/${encodeURIComponent(sid)}/files/${encodeURIComponent(String(fid))}/content`,
    { headers, cache: 'no-store' });
  if (!res.ok || !res.body) return new NextResponse('Not found', { status: 404 });

  const name = (hit.filename || wanted).split('/').pop() || 'download';
  const out = new Headers();
  const media = hit.media_type || res.headers.get('content-type') || 'application/octet-stream';
  out.set('content-type', media);
  // An agent's HTML or SVG file must never run with the console's origin.
  out.set('content-security-policy', relayContentSecurityPolicy(res.headers.get('content-security-policy'), media));
  const len = res.headers.get('content-length');
  if (len) out.set('content-length', len);
  // Attacker-influenceable content served from the console's own origin: nosniff so a text/plain
  // artifact can never be re-interpreted as script, and a filename so a save keeps its extension.
  out.set('x-content-type-options', 'nosniff');
  out.set('content-disposition', contentDisposition('inline', name));
  out.set('cache-control', 'private, no-store');
  return new NextResponse(res.body, { status: 200, headers: out });
}
