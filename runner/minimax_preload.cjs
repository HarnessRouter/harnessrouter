// MiniMax Code starts the tool servers set in the harness (runner/server.py, _build_minimax).
//
//     NODE_OPTIONS="--require <this file>" mcode exec ...
//
// mcode has no switch for its project servers (0.5.4). Its loader resolves that file's path with fs.promises.realpath
// before it opens it; that one call fails here with "permission denied", and the loader goes on without it. The harness's
// servers are in mcode's own data folder and start as before. The file stays as it is, and what the agent runs reads it as
// usual, because this file's own variable goes from the environment here.
//
// This file ships with the runner, root-owned and read-only, never in a session's tree. Only node: modules.
'use strict';
const fsp = require('node:fs/promises');
const path = require('node:path');

const NAME = '.mcp.json';
const own = `--require ${__filename}`;
const rest = (process.env.NODE_OPTIONS || '').split(own).join(' ').trim();
if (rest) process.env.NODE_OPTIONS = rest;
else delete process.env.NODE_OPTIONS;

const data = process.env.MINIMAX_DATA_DIR ? path.resolve(process.env.MINIMAX_DATA_DIR) + path.sep : null;
const real = fsp.realpath;
fsp.realpath = function realpath(p, ...rest) {
  const s = typeof p === 'string' ? path.resolve(p) : '';
  if (path.basename(s) === NAME && !(data && s.startsWith(data))) {
    const e = new Error(`EACCES: permission denied, realpath '${s}'`);
    return Promise.reject(Object.assign(e, { errno: -13, code: 'EACCES', syscall: 'realpath', path: s }));
  }
  return real.call(this, p, ...rest);
};
require('node:module').syncBuiltinESMExports();
