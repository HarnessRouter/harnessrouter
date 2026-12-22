// Z Code starts with the harness's environment (runner/server.py, _build_zcode).
//
//     NODE_OPTIONS="--require <this file>" zcode -p ... --cwd <workspace>
//
// The CLI (0.18.4) has no switch for its start-up read of a .env (its loadCliDotenv). Here that read, and that read alone,
// finds the file empty; an unreadable file would stop the CLI ("Failed to load environment file"). The file stays as it is:
// the CLI's own file tools and what the agent runs read and write it as usual, because nothing else is changed and this
// file's own option goes from the environment here.
//
// This file ships with the runner, root-owned and read-only, never in a session's tree. Only node: modules.
'use strict';
const fs = require('node:fs');
const path = require('node:path');

const own = `--require ${__filename}`;
const rest = (process.env.NODE_OPTIONS || '').split(own).join(' ').trim();
if (rest) process.env.NODE_OPTIONS = rest;
else delete process.env.NODE_OPTIONS;

const NAME = '.env';
const LOADER = /^\s*at (?:\S+\.)?loadCliDotenv \(/;

function fromLoader() {
  const limit = Error.stackTraceLimit;
  Error.stackTraceLimit = 40;
  try {
    return String(new Error().stack).split('\n').some((line) => LOADER.test(line));
  } finally {
    Error.stackTraceLimit = limit;
  }
}

const real = fs.readFileSync;
fs.readFileSync = function readFileSync(p, ...more) {
  const s = typeof p === 'string' ? p : Buffer.isBuffer(p) ? p.toString() : p instanceof URL ? p.pathname : '';
  if (s && path.basename(s) === NAME && fromLoader()) {
    const o = more[0];
    return (typeof o === 'string' ? o : o && o.encoding) ? '' : Buffer.alloc(0);
  }
  return real.call(this, p, ...more);
};
require('node:module').syncBuiltinESMExports();
