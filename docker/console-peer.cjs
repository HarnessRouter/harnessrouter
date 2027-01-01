// Loaded before the console's server when sign-in is off (docker/entrypoint.sh). It says of every connection whether it
// was opened inside this container, and hands that to the console in a header only this process can write: the header's
// value starts with a word made at start, and a header of that name from outside is removed.
//
//   outside  a person's browser or program: through the published port, or on the host itself with host networking
//   inside   a task, an install, a conversion, or anything whose owner can't be told
'use strict';
const http = require('node:http');
const os = require('node:os');
const fs = require('node:fs');
const crypto = require('node:crypto');

const NAME = 'x-hr-peer';
const OWN = [10001, 65534];              // every user the image gives to a process of its own that isn't root's
const seen = new WeakMap();

/** An address as the 32 hex digits of its IPv6 form, a plain IPv4 one as ::ffff:a.b.c.d. '' when it is neither. */
function hex(address) {
  let a = String(address || '').split('%')[0].toLowerCase();
  const v4 = /^(.*:)?(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(a);
  if (v4) {
    const p = v4.slice(2).map(Number);
    if (p.some((n) => n > 255)) return '';
    a = `${v4[1] || '::ffff:'}${((p[0] << 8) | p[1]).toString(16)}:${((p[2] << 8) | p[3]).toString(16)}`;
  }
  if (!/^[0-9a-f:]+$/.test(a) || !a.includes(':')) return '';
  const [l, r] = a.split('::');
  const left = l ? l.split(':') : [], right = r ? r.split(':') : [];
  const fill = a.includes('::') ? 8 - left.length - right.length : 0;
  const all = [...left, ...Array(Math.max(fill, 0)).fill('0'), ...right];
  return all.length === 8 ? all.map((x) => x.padStart(4, '0')).join('') : '';
}

/** The same form from /proc/net/tcp and tcp6, whose 32-bit words are in the machine's byte order. */
function fromProc(word) {
  const w = word.length === 8 ? `0000000000000000FFFF0000${word}` : word;
  let out = '';
  for (let i = 0; i < w.length; i += 8) {
    const part = w.slice(i, i + 8);
    out += os.endianness() === 'LE' ? part.match(/../g).reverse().join('') : part;
  }
  return out.toLowerCase();
}

/** Who holds the other end: {uid, open} from the kernel's table, or null when it isn't on this machine's side. */
function owner(tables, socket) {
  const far = `${hex(socket.remoteAddress)}:${socket.remotePort}`, near = `${hex(socket.localAddress)}:${socket.localPort}`;
  for (const table of tables) {
    for (const line of table.split('\n').slice(1)) {
      const f = line.trim().split(/\s+/);
      if (f.length < 10) continue;
      const [la, lp] = f[1].split(':'), [ra, rp] = f[2].split(':');
      if (`${fromProc(la)}:${parseInt(lp, 16)}` !== far || `${fromProc(ra)}:${parseInt(rp, 16)}` !== near) continue;
      return { uid: Number(f[7]), open: f[3] === '01' && f[9] !== '0' };
    }
  }
  return null;
}

function judge(socket, tables, ownAddresses) {
  const far = hex(socket.remoteAddress);
  if (!far || !socket.remotePort) return 'inside';
  const o = owner(tables, socket);
  // A closed connection has no owner any more and is listed as root's, so only an open one says whose it is.
  if (o) return o.open && Number.isInteger(o.uid) && !(o.uid >= OWN[0] && o.uid <= OWN[1]) ? 'outside' : 'inside';
  return far.startsWith('00000000000000000000ffff7f') || ownAddresses.includes(far) ? 'inside' : 'outside';
}

function look(socket) {
  try {
    const tables = [fs.readFileSync('/proc/net/tcp', 'latin1')];
    try { tables.push(fs.readFileSync('/proc/net/tcp6', 'latin1')); } catch (e) { if (e.code !== 'ENOENT') throw e; }   // no IPv6 here
    return judge(socket, tables, Object.values(os.networkInterfaces()).flat().map((i) => hex(i && i.address)));
  } catch {
    return 'inside';
  }
}

function install() {
  const word = crypto.randomBytes(24).toString('hex');
  process.env.HR_PEER_WORD = word;
  const emit = http.Server.prototype.emit;
  http.Server.prototype.emit = function (event, a, ...rest) {
    if (event === 'connection') seen.set(a, look(a));
    else if ((event === 'request' || event === 'upgrade' || event === 'checkContinue' || event === 'checkExpectation') && a && a.headers) {
      a.headers[NAME] = `${word}:${seen.get(a.socket) || 'inside'}`;
    }
    return emit.call(this, event, a, ...rest);
  };
}

module.exports = { hex, fromProc, owner, judge };
if (process.env.HR_AUTH_DISABLED === '1') install();
