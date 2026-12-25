/** @jest-environment node */
// Every place that looks at the sign-in cookie, and what it does with it. A new one fails here until it is added, and
// it is added only when it asks `signedIn` (selfhost-session.ts), or is behind the middleware, which does through
// `askSignedIn` (selfhost-gate.ts).
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';

const SRC = join(__dirname, '..');
const files = (readdirSync(SRC, { recursive: true }) as string[]).filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));
const read = (f: string) => readFileSync(join(SRC, f), 'utf8').replace(/^\s*\/\/.*$/gm, '');
const having = (re: RegExp) => files.filter((f) => re.test(read(f))).map((f) => relative('.', f)).sort();

const ASKS = ['app/[harness]/[sid]/workspace/[...fpath]/route.ts', 'app/api/harness/[...path]/proxy.ts', 'app/api/memlive/[mid]/[rid]/route.ts', 'app/api/selfhost/signed-in/route.ts', 'lib/selfhost-access.ts', 'middleware.ts'];
const SETS = ['app/api/selfhost/login/route.ts', 'app/api/selfhost/logout/route.ts', 'app/api/selfhost/profile/route.ts'];

test('the cookie is read or set in these places only', () => {
  expect(having(/SESSION_COOKIE|hr_selfhost/)).toEqual([...ASKS, 'lib/selfhost-auth.ts', 'lib/selfhost-gate.ts', ...SETS].sort());
});

test('each that reads it to let someone in asks whether the session is signed in', () => {
  expect(having(/\b(askS|s)ignedIn\(/)).toEqual([...ASKS, 'lib/selfhost-gate.ts', 'lib/selfhost-session.ts'].sort());
  for (const f of ASKS) {
    const src = read(f);
    const reads = src.match(/cookies\??\.get\(SESSION_COOKIE\)/g) || [];
    expect([f, reads.length > 0, (src.match(/\b(askS|s)ignedIn\(/g) || []).length >= reads.length]).toEqual([f, true, true]);
  }
});

test('the signature alone lets nobody in: only the session module and the way to it look at it', () => {
  expect(having(/\bcookieExpiry\b/)).toEqual(['lib/selfhost-auth.ts', 'lib/selfhost-gate.ts', 'lib/selfhost-session.ts']);
});

test('whoever speaks to the gateway as this instance asks, or is behind the middleware', () => {
  // data/workspaces has no check of its own: the middleware never lets /data/ through without one
  expect(having(/HARNESS_INTERNAL_KEY/)).toEqual([...ASKS.filter((f) => f !== 'middleware.ts' && f !== 'lib/selfhost-access.ts' && !f.includes('signed-in')), 'app/data/workspaces/[sid]/[...path]/route.ts'].sort());
  expect(read('lib/selfhost-access.ts')).toContain("!path.startsWith('/api/') && !path.startsWith('/data/') && STATIC_ASSET");
});
