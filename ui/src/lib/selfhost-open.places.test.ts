/** @jest-environment node */
// Every place that lets a request in because sign-in is off asks consoleOpenTo (selfhost-open.ts). A new one fails here until it
// does, and until it is added.
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';

const SRC = join(__dirname, '..');
const files = (readdirSync(SRC, { recursive: true }) as string[]).filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));
const read = (f: string) => readFileSync(join(SRC, f), 'utf8').replace(/^\s*(\/\/|import ).*$/gm, '');
const having = (re: RegExp) => files.filter((f) => re.test(read(f))).map((f) => relative('.', f)).sort();

// the four that speak to the gateway as this instance, and the two gates before every page and every call
const RELAYS = ['app/[harness]/[sid]/workspace/[...fpath]/route.ts', 'app/api/harness/[...path]/proxy.ts',
  'app/api/memlive/[mid]/[rid]/route.ts', 'app/data/workspaces/[sid]/[...path]/route.ts'];
const ASKS = [...RELAYS, 'lib/selfhost-access.ts', 'middleware.ts'].sort();
// these say whether there is a sign-in at all, and let nobody in by it
const SAYS = ['app/api/selfhost/login/route.ts', 'app/api/selfhost/profile/route.ts', 'app/api/selfhost/session/route.ts', 'lib/selfhost-auth.ts'];

test('sign-in being off is read in these places only, and each that lets in asks', () => {
  expect(having(/\bAUTH_DISABLED\b/)).toEqual([...ASKS, ...SAYS].sort());
  expect(having(/\bconsoleOpenTo\(/)).toEqual([...ASKS, 'lib/selfhost-open.ts'].sort());
});

test('whoever holds the instance\'s own key is one of the four', () => {
  expect(having(/HARNESS_INTERNAL_KEY/)).toEqual([...RELAYS].sort());
});
