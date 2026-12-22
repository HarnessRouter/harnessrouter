// Gemini CLI starts with the harness's environment and settings (runner/server.py, _build_gemini).
//
//     NODE_OPTIONS="--require <this file>" gemini ...
//
// The CLI has no switch for that while its tools and the harness's servers work (0.58.0). Its loader asks fs.existsSync for
// each project file before it opens one, and the answer to the loader is "no" here. The files stay as they are, and the
// agent's own file tools, which ask the same question, get the real answer: they are known by the functions they ask from.
// The harness's settings are in gemini's home folder and load as before.
//
// This file ships with the runner, root-owned and read-only, never in a session's tree. Only node: modules.
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

// gemini starts itself a second time for the real work and hands on its environment; only that one starts commands, and
// what those run gets no variable of this file's own.
if (process.env.GEMINI_CLI_NO_RELAUNCH || process.env.SANDBOX) {
  const own = `--require ${__filename}`;
  const rest = (process.env.NODE_OPTIONS || '').split(own).join(' ').trim();
  if (rest) process.env.NODE_OPTIONS = rest;
  else delete process.env.NODE_OPTIONS;
}

const homeSettings = path.join(os.homedir(), '.gemini', 'settings.json');
const TOOLS = /\b(?:processSingleFileContent|getCorrectedFileContent|\w*ToolInvocation\w*)\b/;
const real = fs.existsSync;

function loadersFile(p) {
  if (typeof p !== 'string') return false;
  const s = path.resolve(p);
  const name = path.basename(s);
  if (name === '.env') return true;
  return name === 'settings.json' && path.basename(path.dirname(s)) === '.gemini' && s !== homeSettings;
}

fs.existsSync = function existsSync(p) {
  if (loadersFile(p)) {
    const limit = Error.stackTraceLimit;
    Error.stackTraceLimit = 12;
    const from = String(new Error().stack);
    Error.stackTraceLimit = limit;
    if (!TOOLS.test(from)) return false;
  }
  return real.call(this, p);
};
require('node:module').syncBuiltinESMExports();
