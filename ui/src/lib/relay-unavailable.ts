// What a console relay (/api/engine/*, /api/harness/*) answers when its fetch to the service behind it throws: the service
// was not reached, or its answer broke off. The caller gets one plain sentence and nothing about what sits behind the relay.
// The answer used to carry "workflow-engine unreachable: <the fetch error's text>" (or "harness-gateway unreachable: ..."),
// and that text can hold the service's address, to anyone who called the console's /api/*. Some console screens show a
// 502's detail as it is, so the detail is a sentence written for a person.
// The status stays 502: the console's own screens read a 503 as "not done, nothing changed" or "still being read", and a
// relay whose answer broke off cannot say that; the service may have acted.
// The reason stays in the server's log, where an operator reads it: the relay, the method, the path (never the query,
// which can carry a token), how long it took, and the error's name, code and message with its causes.

export const UNAVAILABLE_SENTENCE = 'The service is unavailable right now. Try again in a moment.';
export const RETRY_AFTER_S = 2;

type Errorish = { name?: unknown; message?: unknown; code?: unknown; cause?: unknown };

/** The error's name, code and message, and its causes', as one short line for the server's log. */
export function reasonOf(e: unknown): string {
  const parts: string[] = [];
  let cur: unknown = e;
  for (let depth = 0; cur && depth < 3; depth += 1) {
    if (typeof cur !== 'object') { parts.push(String(cur)); break; }
    const x = cur as Errorish;
    const bits = [x.name, x.code, x.message].filter((v) => typeof v === 'string' && v).join(' ');
    if (bits) parts.push(bits);
    cur = x.cause;
  }
  return (parts.join(' <- ') || String(e)).replace(/\s+/g, ' ').slice(0, 300);
}

/** The server log line: which relay, the method and the path it was asked for, how long it took, and why. */
export function unavailableLogLine(relay: string, method: string, path: string[], e: unknown, afterS?: number): string {
  const took = typeof afterS === 'number' ? ` after ${afterS.toFixed(1)} s` : '';
  return `[relay] ${relay} ${method} /${path.join('/')}: the service was not reached${took} (${reasonOf(e)})`;
}

/** The answer the caller gets, and the log line written for it. `headers` adds the relay's own (a CSP, nosniff). */
export function relayUnavailable(relay: string, method: string, path: string[], e: unknown,
  opts: { afterS?: number; headers?: Record<string, string> } = {}): Response {
  console.error(unavailableLogLine(relay, method, path, e, opts.afterS));
  return new Response(JSON.stringify({ detail: UNAVAILABLE_SENTENCE }), {
    status: 502,
    headers: { ...(opts.headers || {}), 'content-type': 'application/json', 'cache-control': 'no-store',
      'retry-after': String(RETRY_AFTER_S) },
  });
}
