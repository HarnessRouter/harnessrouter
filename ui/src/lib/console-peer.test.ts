/** @jest-environment node */
// docker/console-peer.cjs: whose connection it is, from the kernel's own table.
import { join } from 'node:path';
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { hex, judge } = require(join(__dirname, '../../../docker/console-peer.cjs')) as {
  hex: (a: string) => string; judge: (s: object, tables: string[], own: string[]) => string };

const HEAD = '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n';
const line = (la: string, ra: string, st: string, uid: number, inode: number) =>
  `   1: ${la} ${ra} ${st} 00000000:00000000 00:00000000 00000000 ${uid}        0 ${inode} 1 0000000000000000 20 4 30 10 -1\n`;
const S = { remoteAddress: '127.0.0.1', remotePort: 40000, localAddress: '127.0.0.1', localPort: 3000 };
const mine = (uid: number, st = '01', inode = 77) => HEAD + line('0100007F:0BB8', '0100007F:9C40', '01', 10001, 5) + line('0100007F:9C40', '0100007F:0BB8', st, uid, inode);

test('addresses have one form', () => {
  expect(hex('127.0.0.1')).toBe('00000000000000000000ffff7f000001');
  expect(hex('::ffff:127.0.0.1')).toBe(hex('127.0.0.1'));
  expect(hex('::ffff:7f00:1')).toBe(hex('127.0.0.1'));
  expect(hex('::1')).toBe(`${'0'.repeat(31)}1`);
  expect(hex('fe80::1%eth0')).toBe('fe800000000000000000000000000001');
  for (const bad of ['', 'x', '1.2.3.999', undefined as unknown as string]) expect(hex(bad)).toBe('');
});

test('a user of the image is inside; root and a person of the host are not', () => {
  for (const uid of [10001, 18001, 19001, 20000, 59999, 65533, 65534]) expect([uid, judge(S, [mine(uid)], [])]).toEqual([uid, 'inside']);
  for (const uid of [0, 501, 1000]) expect([uid, judge(S, [mine(uid)], [])]).toEqual([uid, 'outside']);
});

test('a connection its owner has closed says nothing about who it was', () => {
  for (const st of ['04', '05', '06', '08', '09']) expect([st, judge(S, [mine(0, st, 0)], [])]).toEqual([st, 'inside']);
  expect(judge(S, [mine(0, '01', 0)], [])).toBe('inside');
});

test('found in the IPv6 table too, also as a mapped IPv4 address', () => {
  const m = HEAD + line('0000000000000000FFFF00000100007F:9C40', '0000000000000000FFFF00000100007F:0BB8', '01', 20001, 9);
  expect(judge(S, [HEAD, m], [])).toBe('inside');
  const six = { remoteAddress: '::1', remotePort: 40000, localAddress: '::1', localPort: 3000 };
  expect(judge(six, [HEAD, HEAD + line('00000000000000000000000001000000:9C40', '00000000000000000000000001000000:0BB8', '01', 1000, 9)], [hex('::1')])).toBe('outside');
});

test('not in the table: outside, unless it came from an address of this container', () => {
  const own = [hex('172.17.0.2'), hex('::1')];
  expect(judge({ ...S, remoteAddress: '172.17.0.1', localAddress: '172.17.0.2' }, [mine(20000)], own)).toBe('outside');
  expect(judge({ ...S, remoteAddress: '172.17.0.2', localAddress: '172.17.0.2' }, [HEAD], own)).toBe('inside');
  expect(judge({ ...S, remoteAddress: '127.9.9.9' }, [HEAD], own)).toBe('inside');
  expect(judge({ ...S, remoteAddress: '::1', localAddress: '::1' }, [HEAD], own)).toBe('inside');
  expect(judge({ ...S, remoteAddress: undefined }, [HEAD], own)).toBe('inside');
});
