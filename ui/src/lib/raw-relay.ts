// A route handler (Request in, Response out) run on Node's own request and response, for bodies of any size.
//
// Next reads the whole body of a route in app/ into memory as fast as it arrives, whoever is waiting for it, and before
// the handler has said whether the sender may send at all. Here the body is read only as the handler asks for it: a slow
// reader slows the sender down, and a body nobody asked for is never kept.
import type { IncomingMessage, ServerResponse } from 'node:http';
import { NextRequest } from 'next/server';

/** The body, read as it is asked for. Not asked for any more, the rest is let go by unread, so that the answer still
 *  reaches a sender who is not finished. A sender who goes away midway is an error, never an end. */
export function bodyOf(req: IncomingMessage): ReadableStream<Uint8Array> {
  let over = false;
  let begun = false;
  return new ReadableStream<Uint8Array>({
    pull(out) {
      if (!begun) {
        begun = true;
        const fail = () => { if (!over) { over = true; out.error(new Error('the sender went away before the end')); } };
        req.on('data', (d: Buffer) => {
          if (over) return;
          out.enqueue(d);
          req.pause();
        });
        req.on('end', () => { if (!over) { over = true; out.close(); } });
        req.on('error', fail);
        req.on('close', () => { if (!req.complete) fail(); });
        if (req.destroyed && !req.complete) fail();
      }
      req.resume();
    },
    cancel() { over = true; req.resume(); },
  }, { highWaterMark: 0 });
}

const gone = (res: ServerResponse) => res.destroyed || res.writableEnded;

/** Lets go by, unread, what is still coming. An answer that ended before its request did would close the connection
 *  under a sender who is not finished, who would then never see it. */
const rest = (req: IncomingMessage) => new Promise<void>((done) => {
  if (req.complete || req.destroyed) { done(); return; }
  req.on('end', done);
  req.on('close', done);
  req.removeAllListeners('data');
  req.resume();
});

/** The handler's answer, sent as it comes and no faster than it is taken. A reader who leaves ends its source. */
export async function answer(req: IncomingMessage, res: ServerResponse, from: Response): Promise<void> {
  res.statusCode = from.status;
  from.headers.forEach((v, k) => { if (k !== 'set-cookie') res.setHeader(k, v); });
  const cookies = from.headers.getSetCookie();
  if (cookies.length) res.setHeader('set-cookie', cookies);
  if (!from.body) { res.flushHeaders(); await rest(req); res.end(); return; }
  const reader = from.body.getReader();
  let wake = () => {};
  const left = () => { wake(); void reader.cancel().catch(() => {}); };
  res.on('close', left);
  res.on('drain', () => wake());
  res.flushHeaders();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done || gone(res)) break;
      if (!res.write(value) && !gone(res)) await new Promise<void>((go) => { wake = go; });
    }
    res.off('close', left);
    await rest(req);
    if (!gone(res)) res.end();
  } catch {
    // the source broke off: so does the answer, which otherwise would look complete
    res.destroy();
  }
}

/** The request as a handler in app/ gets it. For one that only reads, its signal says when the reader has left. */
export function requestOf(req: IncomingMessage, res: ServerResponse): NextRequest {
  const headers = new Headers();
  for (const [k, v] of Object.entries(req.headers)) for (const x of Array.isArray(v) ? v : v === undefined ? [] : [v]) headers.append(k, x);
  const bare = req.method === 'GET' || req.method === 'HEAD';
  const left = new AbortController();
  if (bare) res.on('close', () => { if (!res.writableFinished) left.abort(); });
  return new NextRequest(new URL(req.url || '/', `http://localhost:${process.env.PORT || 3000}`), {
    method: req.method, headers, signal: left.signal, ...(bare ? {} : { body: bodyOf(req), duplex: 'half' }),
  } as ConstructorParameters<typeof NextRequest>[1]);
}
