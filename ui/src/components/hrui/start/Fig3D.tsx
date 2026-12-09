'use client';
// PROTOTYPE (Vivian, 2026-12-04): the agent figure in real 3D, to see how near the matte toy-brick reference render
// a live drawing can come. Every piece is one of the setup's own bricks, as in tower.ts.
//   the head   is the same for every agent, whatever its body: one milky cube, the face low on its front, and on
//              top the nine studs of HarnessRouter's own brick. It is what makes them one family, and it cannot be
//              cropped away (Vivian, 12-04). Its eyes are shut until an app is connected.
//   on the head the setup's parts, each on the stud the tower gives it (tower.ts PART_AT): plugins at the back left,
//              skills at the back right, tools at the front left, its environment at the front right, its memory in
//              the middle; one brick for each it has, stacked, three high at most, as the tower stacks them.
//   the body   is what differs: `owl` here beside the first `robot`.
//   the base   HarnessRouter's nine-stud brick with the logo, under all of them: where the brand is shown.
//
// The 3D library is three.js, loaded from /vendor only when a figure is first shown, so no page pays for it before.
// It is a file in public/ for this prototype; if the figure stays, it becomes a dependency with its types, and the
// `Three = any` below goes. Where WebGL is not to be had, `onFail` is called and the caller keeps its SVG figure.
import { useEffect, useRef } from 'react';
import type { Tower } from '../tower';

export type FigKind = 'cat' | 'fox' | 'penguin' | 'rabbit' | 'robot' | 'owl';
export const FIG_KINDS: readonly FigKind[] = ['cat', 'fox', 'penguin', 'rabbit', 'robot', 'owl'];
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- prototype: three.js is loaded at run time, untyped
type Three = any;

let lib: Promise<Three> | null = null;
function three(): Promise<Three> {
  // kept from the bundler on purpose: it is a file the browser fetches, not a module of the build
  if (!lib) lib = (new Function('u', 'return import(u)') as (u: string) => Promise<Three>)('/vendor/three.module.min.js');
  return lib;
}

const C = { body: 0x8793e8, base: 0x3d66f5, head: 0xf7f7fd, memory: 0xf8cf62, skill: 0xb69cf4, plugin: 0xf5a674, tool: 0xf49ab9, env: 0x8fd9cd, ink: 0x34365f, cheek: 0xff9db5, bodyDark: 0x6470cf };

/** HarnessRouter's mark (public/brand/hr-mark-nav.svg, its own strokes) in one colour, as a picture to lay on a brick. */
/** A count, for a stack that stands for more parts than its three bricks. */
function countCanvas(n: number): HTMLCanvasElement {
  const cv = document.createElement('canvas'); cv.width = cv.height = 128;
  const x = cv.getContext('2d');
  if (!x) return cv;
  x.fillStyle = '#fff'; x.font = '700 84px system-ui, sans-serif'; x.textAlign = 'center'; x.textBaseline = 'middle';
  x.fillText(String(n), 64, 70);
  return cv;
}
function markCanvas(color = '#fff'): HTMLCanvasElement {
  const n = 256, cv = document.createElement('canvas'); cv.width = cv.height = n;
  const x = cv.getContext('2d');
  if (!x) return cv;
  const k = n / 1216.7;
  x.setTransform(k, 0, 0, k, 21.5 * k, 98.6 * k);
  x.strokeStyle = x.fillStyle = color; x.lineWidth = 190; x.lineCap = 'round'; x.lineJoin = 'round';
  x.stroke(new Path2D('M73.5 -3.6 L73.5 1023.1'));
  x.stroke(new Path2D('M73.5 597 A270 270 0 0 1 343.5 327 A270 270 0 0 1 613.5 597'));
  x.stroke(new Path2D('M613.5 1023.1 L613.5 597 A175 175 0 0 1 788.5 422 L930.2 422'));
  const tip = new Path2D('M930.2 247 L1180.2 422 L930.2 597 Z'); x.lineWidth = 30; x.fill(tip); x.stroke(tip);
  return cv;
}

/** The whole logo (public/harnessrouter-wordmark.svg: the mark, then "harnessrouter." in its heavy sans) in white,
 *  for the base of a figure large enough to read it. Its box is the file's own, 376 by 64. */
function wordmarkCanvas(): HTMLCanvasElement {
  const k = 4, cv = document.createElement('canvas'); cv.width = 376 * k; cv.height = 64 * k;
  const x = cv.getContext('2d');
  if (!x) return cv;
  x.strokeStyle = x.fillStyle = '#fff'; x.lineCap = 'round'; x.lineJoin = 'round';
  const m = 0.046026 * k;
  x.setTransform(m, 0, 0, m, (4 + 21.5 * 0.046026) * k, (4 + 98.6 * 0.046026) * k);
  x.lineWidth = 190;
  x.stroke(new Path2D('M73.5 -3.6 L73.5 1023.1'));
  x.stroke(new Path2D('M73.5 597 A270 270 0 0 1 343.5 327 A270 270 0 0 1 613.5 597'));
  x.stroke(new Path2D('M613.5 1023.1 L613.5 597 A175 175 0 0 1 788.5 422 L930.2 422'));
  const tip = new Path2D('M930.2 247 L1180.2 422 L930.2 597 Z'); x.lineWidth = 30; x.fill(tip); x.stroke(tip);
  x.setTransform(k, 0, 0, k, 0, 0);
  x.font = "800 34px 'Segoe UI','Helvetica Neue',Arial,sans-serif"; x.textBaseline = 'alphabetic';
  x.fillText('harnessrouter.', 72, 43);
  return cv;
}

/** What kind of creature a setup is, from what it is for (Vivian, 12-04):
 *    money and records  an owl      support            a penguin     marketing   a rabbit
 *    research           a fox       code               a robot       all else    a cat
 *  Animals, and the one robot: a face belongs on a creature, not on a thing (Vivian, 12-04: a rocket with a face
 *  read as strange).
 *  PROTOTYPE: read from the words of its name and instructions. To be decided once, when a setup is made, and kept
 *  with it, so a setup never changes creature. */
export function figKind(about: string): FigKind {
  const t = about.toLowerCase();
  if (/tax|book|account|audit|invoice|ledger|financ|payroll|expense/.test(t)) return 'owl';
  if (/support|customer|help ?desk|service|ticket|faq|visitor|chatbot/.test(t)) return 'penguin';
  if (/research|analy|insight|survey|investigat/.test(t)) return 'fox';
  if (/marketing|launch|campaign|copywrit|brand|growth|sales|social|seo/.test(t)) return 'rabbit';
  if (/\bcode|coding|developer|engineer|program|deploy|debug|pull request|\brepo/.test(t)) return 'robot';
  return 'cat';
}

function build(T: Three, o: Tower, kind: FigKind, wordmark: boolean) {
  const g = new T.Group();
  // it is put together in the order a builder would: the base, what it stands on, its body, its head, then its parts.
  // Each piece remembers its stage and where it rests, so the drawing can land them one stage after another
  let stage = 0;
  const add = (m: Three) => { m.userData.stage = stage; m.userData.rest = m.position.y; g.add(m); };
  const mats = new Map<number, Three>();
  const mat = (c: number) => { let m = mats.get(c); if (!m) { m = new T.MeshPhysicalMaterial({ color: c, roughness: 0.82, metalness: 0, sheen: 0.5, sheenRoughness: 0.55, sheenColor: 0xffffff }); mats.set(c, m); } return m; };
  // a brick: a box with every edge rounded. Tower units: x to the right, y to the front, z up
  const brick = (x0: number, y0: number, z0: number, x1: number, y1: number, z1: number, c: number, r = 0.14) => {
    const w = x1 - x0, d = y1 - y0, h = z1 - z0, b = Math.min(r, w / 2.2, d / 2.2, h / 2.2), cr = Math.min(b * 1.6, (w - 2 * b) / 2, (d - 2 * b) / 2);
    const s = new T.Shape(), hw = w / 2 - b, hd = d / 2 - b;
    s.moveTo(-hw + cr, -hd); s.lineTo(hw - cr, -hd); s.quadraticCurveTo(hw, -hd, hw, -hd + cr); s.lineTo(hw, hd - cr); s.quadraticCurveTo(hw, hd, hw - cr, hd);
    s.lineTo(-hw + cr, hd); s.quadraticCurveTo(-hw, hd, -hw, hd - cr); s.lineTo(-hw, -hd + cr); s.quadraticCurveTo(-hw, -hd, -hw + cr, -hd);
    const geo = new T.ExtrudeGeometry(s, { depth: h - 2 * b, bevelEnabled: true, bevelThickness: b, bevelSize: b, bevelSegments: 5, curveSegments: 8 });
    geo.rotateX(-Math.PI / 2);
    const m = new T.Mesh(geo, mat(c)); m.position.set(x0 + w / 2, z0 + b, y0 + d / 2); m.castShadow = true; m.receiveShadow = true; add(m); return m;
  };
  const stud = (x: number, y: number, z: number, c: number, sc = 1) => {
    const r = 0.34 * sc, h = 0.2 * sc, geo = new T.CylinderGeometry(r, r, h, 36), m = new T.Mesh(geo, mat(c));
    m.position.set(x, z + h / 2 - 0.01, y); m.castShadow = true; m.receiveShadow = true; add(m);
    const cap = new T.Mesh(new T.CylinderGeometry(r * 0.93, r, 0.035 * sc, 36), mat(c)); cap.position.set(x, z + h + 0.0175 * sc - 0.01, y); add(cap);
  };
  // the base every agent stands on: HarnessRouter's own blue, three studs by three
  const B0 = -0.45, B1 = 6.45, Y0 = -0.15, Y1 = 6.75;
  brick(B0, Y0, -1.15, B1, Y1, 0, C.base, 0.18);
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) stud(B0 + 1.15 + i * 2.3, Y0 + 1.15 + j * 2.3, 0, C.base, 1.75);
  // the base carries HarnessRouter's mark on its front and on the side that shows beside it (Vivian, 12-04)
  const tex = new T.CanvasTexture(markCanvas()); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 8;
  const markMat = new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false });
  // large, its front carries the whole logo; small, the mark alone, which is all that would read
  if (wordmark) {
    const wt = new T.CanvasTexture(wordmarkCanvas()); wt.colorSpace = T.SRGBColorSpace; wt.anisotropy = 8;
    const wm = new T.Mesh(new T.PlaneGeometry(5.5, 5.5 * 64 / 376), new T.MeshBasicMaterial({ map: wt, transparent: true, depthWrite: false }));
    wm.position.set(3, -0.575, Y1 + 0.006); add(wm);
  } else { const front = new T.Mesh(new T.PlaneGeometry(0.92, 0.92), markMat); front.position.set(3, -0.575, Y1 + 0.006); add(front); }
  const side = new T.Mesh(new T.PlaneGeometry(0.92, 0.92), markMat); side.rotation.y = Math.PI / 2; side.position.set(B1 + 0.006, -0.575, 3.3); add(side);
  stage = 1;
  const awake = o.st.product === 'built' || o.st.product === 'run';
  // the face, on the head's front (y = fy), centred at x = 3, eyes at height ez
  const face = (fy: number, ez: number, spread: number, mid: 'beak' | 'nose' | 'smile') => {
    const ink = new T.MeshStandardMaterial({ color: C.ink, roughness: 0.35 }), y = fy + 0.012;
    [-1, 1].forEach((sgn) => {
      const x = 3 + sgn * spread;
      if (awake) {
        const e = new T.Mesh(new T.SphereGeometry(0.4, 32, 24), ink); e.scale.set(1, 1, 0.3); e.position.set(x, ez, y); add(e);
        const hl = new T.Mesh(new T.SphereGeometry(0.12, 16, 12), new T.MeshBasicMaterial({ color: 0xffffff })); hl.scale.set(1, 1, 0.3); hl.position.set(x + 0.13, ez + 0.14, y + 0.11); add(hl);
      } else {
        const e = new T.Mesh(new T.TorusGeometry(0.34, 0.075, 12, 32, Math.PI), ink); e.rotation.z = Math.PI; e.scale.set(1, 0.75, 0.6); e.position.set(x, ez + 0.1, y); add(e);
      }
      const ch = new T.Mesh(new T.CircleGeometry(0.36, 32), new T.MeshBasicMaterial({ color: C.cheek, transparent: true, opacity: 0.5 })); ch.scale.set(1.25, 0.8, 1); ch.position.set(x + sgn * 0.62, ez - 0.62, y); add(ch);
    });
    const smile = (w: number, dy: number) => { const m = new T.Mesh(new T.TorusGeometry(w, 0.055, 10, 24, Math.PI), ink); m.rotation.z = Math.PI; m.scale.set(1, 0.8, 0.6); m.position.set(3, ez - dy, y); add(m); };
    if (mid === 'beak') { const bk = new T.Mesh(new T.ConeGeometry(0.3, 0.5, 4, 1), mat(C.bodyDark)); bk.rotation.set(Math.PI / 2 + 0.5, Math.PI / 4, 0); bk.position.set(3, ez - 0.5, y + 0.12); bk.castShadow = true; add(bk); }
    else if (mid === 'nose') { const n = new T.Mesh(new T.SphereGeometry(0.15, 20, 14), ink); n.scale.set(1.25, 0.85, 0.5); n.position.set(3, ez - 0.36, y + 0.02); add(n); smile(0.17, 0.5); }
    else smile(0.2, 0.52);
  };
  // the head every agent has: from height S, its nine studs on top, the setup's parts on the studs the tower gives them
  const HX0 = 0.55, HX1 = 5.45, HY0 = 0.75, HY1 = 5.25, HH = 3.3;
  const head = (S: number, mid: 'beak' | 'nose' | 'smile') => {
    const H = S + HH, cw = (HX1 - HX0) / 3, cd = (HY1 - HY0) / 3;
    stage = 3;
    brick(HX0, HY0, S, HX1, HY1, H, C.head, 0.32);
    // the maker's mark, as a toy carries it: small, pressed into the side of the head in the head's own shade, behind
    // the ear. It is there when you look for it and never competes with the face (Vivian, 12-04: the head carries the
    // logo, so the family is ours even with the base cropped away)
    const st = new T.CanvasTexture(markCanvas('#aab1e3')); st.colorSpace = T.SRGBColorSpace; st.anisotropy = 8;
    const stamp = new T.Mesh(new T.PlaneGeometry(0.78, 0.78), new T.MeshBasicMaterial({ map: st, transparent: true, depthWrite: false, opacity: 0.95 }));
    stamp.rotation.y = Math.PI / 2; stamp.position.set(HX1 + 0.006, S + 0.72, HY1 - 0.95); add(stamp);
    const at = (i: number, j: number): [number, number] => [HX0 + cw * (i + 0.5), HY0 + cd * (j + 0.5)];
    // column and row of each part on the nine: the tower's own places (x to the right, y to the front)
    const SLOT: [keyof Tower['parts'], number, number, number][] = [['plugin', 0, 0, C.plugin], ['skill', 2, 0, C.skill], ['mcp', 0, 2, C.tool], ['env', 2, 2, C.env], ['memory', 1, 1, C.memory]];
    const taken = new Set<string>();
    SLOT.forEach(([k, i, j]) => { if (o.parts[k]) taken.add(i + ',' + j); });
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) if (!taken.has(i + ',' + j)) { const [x, y] = at(i, j); stud(x, y, H, C.head, 1.2); }
    face(HY1, S + 1.4, 1.0, mid);
    stage = 4;
    SLOT.forEach(([k, i, j, c]) => {
      const all = o.parts[k] || 0, n = Math.min(all, 3); if (!n) return;
      const [x, y] = at(i, j), w = cw * 0.84, d = cd * 0.84, bh = 0.55;
      for (let q = 0; q < n; q++) brick(x - w / 2, y - d / 2, H + q * bh, x + w / 2, y + d / 2, H + (q + 1) * bh, c, 0.1);
      stud(x, y, H + n * bh, c, 1.05);
      // three bricks is as high as a stack goes; past that its top brick carries the real count, as the tower's does
      if (all > 3) {
        const tx = new T.CanvasTexture(countCanvas(all)); tx.colorSpace = T.SRGBColorSpace; tx.anisotropy = 8;
        const lab = new T.Mesh(new T.PlaneGeometry(bh * 0.92, bh * 0.92), new T.MeshBasicMaterial({ map: tx, transparent: true, depthWrite: false }));
        lab.position.set(x, H + (n - 0.5) * bh, y + d / 2 + 0.008); add(lab);
      }
    });
    return H;
  };
  // the body's kit: what the creatures are put together from
  const body = (...b: [number, number, number, number, number, number, number?][]) => { stage = 2; b.forEach((q) => brick(q[0], q[1], q[2], q[3], q[4], q[5], q[6] ?? C.body)); };
  const feet = (...b: [number, number, number, number, number, number, number?][]) => { stage = 1; b.forEach((q) => brick(q[0], q[1], q[2], q[3], q[4], q[5], q[6] ?? C.body, 0.12)); };
  // pointed ears at the head's two sides, clear of its top, which is for the setup's parts
  const ears = (H: number, h: number, c = C.body) => {
    stage = 3;
    [HX0 + 0.25, HX1 - 0.25].forEach((x) => {
      const e = new T.Mesh(new T.ConeGeometry(0.72, h, 4, 1), mat(c)); e.rotation.y = Math.PI / 4; e.position.set(x, H + h / 2 - 0.12, HY0 + 1.0); e.castShadow = true; add(e);
    });
  };
  const sideEars = (H: number) => { stage = 3; brick(HX0 - 0.5, 2.2, H - 1.5, HX0 + 0.1, 3.8, H + 0.3, C.body, 0.16); brick(HX1 - 0.1, 2.2, H - 1.5, HX1 + 0.5, 3.8, H + 0.3, C.body, 0.16); };
  if (kind === 'owl') {
    feet([1.5, 3.3, 0, 2.7, 4.9, 0.45], [3.3, 3.3, 0, 4.5, 4.9, 0.45]);
    body([0.95, 1.95, 0.45, 5.05, 4.55, 1.75], [0.6, 1.7, 1.75, 5.4, 4.8, 3.0], [0.95, 1.95, 3.0, 5.05, 4.55, 3.85],
      [-0.2, 2.3, 0.95, 0.6, 4.1, 3.3], [5.4, 2.3, 0.95, 6.2, 4.1, 3.3]);                      // agent harness, model, instructions; wings
    sideEars(head(3.85, 'beak'));
  } else if (kind === 'penguin') {
    feet([1.3, 3.6, 0, 2.7, 5.2, 0.32, C.bodyDark], [3.3, 3.6, 0, 4.7, 5.2, 0.32, C.bodyDark]);
    body([0.85, 1.75, 0.32, 5.15, 4.55, 1.9], [1.05, 1.9, 1.9, 4.95, 4.45, 3.1],
      [1.75, 4.4, 0.6, 4.25, 4.66, 2.8, C.head],                                                // its white front
      [0.15, 2.35, 0.9, 0.85, 3.95, 2.8], [5.15, 2.35, 0.9, 5.85, 3.95, 2.8]);                  // flippers
    head(3.1, 'beak');
  } else if (kind === 'cat' || kind === 'fox') {
    const fox = kind === 'fox';
    feet([1.45, 4.2, 0, 2.55, 5.1, 0.5], [3.45, 4.2, 0, 4.55, 5.1, 0.5]);                       // front paws
    body([1.0, 1.7, 0, 5.0, 4.4, 1.5], [1.35, 1.95, 1.5, 4.65, 4.3, 2.6]);                      // sitting: haunches, chest
    stage = 2;
    if (fox) { brick(5.0, 1.0, 0.15, 6.45, 2.5, 2.3, C.body, 0.22); brick(5.0, 1.0, 2.3, 6.45, 2.5, 3.15, C.head, 0.22); }   // a brush, white at its tip
    else { brick(5.0, 1.4, 0, 5.75, 2.2, 2.2, C.body, 0.16); brick(5.0, 1.4, 2.2, 6.5, 2.2, 2.9, C.body, 0.16); }             // a tail, up and over
    ears(head(2.6, 'nose'), fox ? 1.55 : 1.05);
  } else if (kind === 'rabbit') {
    feet([1.3, 4.1, 0, 2.6, 5.3, 0.45], [3.4, 4.1, 0, 4.7, 5.3, 0.45]);                         // long feet, forward
    body([1.0, 1.7, 0, 5.0, 4.4, 1.5], [1.35, 1.95, 1.5, 4.65, 4.3, 2.6]);
    stage = 2; brick(2.3, 0.95, 0.35, 3.7, 1.9, 1.5, C.head, 0.34);                            // a white scut behind
    const H = head(2.6, 'nose');
    stage = 3;                                                                                  // two long ears, upright at its sides
    brick(HX0 - 0.35, 2.3, H - 0.9, HX0 + 0.35, 3.5, H + 2.3, C.body, 0.3); brick(HX1 - 0.35, 2.3, H - 0.9, HX1 + 0.35, 3.5, H + 2.3, C.body, 0.3);
  } else {
    const F = 0.65, L = 1.7, Bm = L + 1.2, Ch = Bm + 1.2, S = Ch + 0.6, A = Ch - 1.9;
    stage = 1;
    brick(0.9, 2.1, F, 2.6, 3.9, L, C.body); brick(0.7, 1.9, 0, 2.8, 4.6, F, C.body); stud(1.75, 4.15, F, C.body, 1.05);
    brick(3.4, 2.1, F, 5.1, 3.9, L, C.body); brick(3.2, 1.9, 0, 5.3, 4.6, F, C.body); stud(4.25, 4.15, F, C.body, 1.05);
    body([0.6, 1.8, L, 5.4, 4.2, Bm], [0.6, 1.8, Bm, 5.4, 4.2, Ch], [0.1, 1.6, Ch, 5.9, 4.4, S], [-1.15, 2.35, A, -0.1, 3.65, Ch], [6.1, 2.35, A, 7.15, 3.65, Ch]);
    head(S, 'smile');
  }
  return g;
}

/** The figure, drawn in 3D. Drag it to turn it. `onFail`: WebGL or the library could not be had. */
export function Fig3D({ tower, kind, label, onFail, wordmark = false, built = false }: { tower: Tower; kind: FigKind; label: string; onFail: () => void; wordmark?: boolean;
  /** shown whole at once, not built piece by piece: where it is switched to and from, and should not stir */
  built?: boolean }) {
  const host = useRef<HTMLDivElement | null>(null);
  const fail = useRef(onFail); fail.current = onFail;
  // A setup's row is drawn again on every read and task event, each time with a new tower object of the same parts.
  // The scene is built again only when what it draws changes: rebuilding it for each new object made a new WebGL
  // context each time (a browser keeps about sixteen, then drops the oldest) and played the build again (review of
  // #421, 12-06).
  const tw = useRef(tower); tw.current = tower;
  const drawn = JSON.stringify([tower.harness, tower.model, tower.parts, tower.st]);
  useEffect(() => {
    const el = host.current; if (!el) return;
    let gone = false, stop = () => {};
    const tower = tw.current;
    three().then((T) => {
      if (gone) return;
      const W = el.clientWidth || 160, Hh = el.clientHeight || 200;
      const r = new T.WebGLRenderer({ antialias: true, alpha: true });
      r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 3)); r.setSize(W, Hh, false);
      r.shadowMap.enabled = true; r.shadowMap.type = T.PCFSoftShadowMap; r.toneMapping = T.NoToneMapping;
      r.domElement.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;cursor:grab';
      el.appendChild(r.domElement);
      const scene = new T.Scene(), fig = build(T, tower, kind, wordmark), pivot = new T.Group();
      fig.position.set(-3, 0, -3.3); pivot.add(fig); scene.add(pivot);
      const ground = new T.Mesh(new T.PlaneGeometry(60, 60), new T.ShadowMaterial({ opacity: 0.13, color: 0x2b3270 }));
      ground.rotation.x = -Math.PI / 2; ground.position.y = -1.16; ground.receiveShadow = true; scene.add(ground);
      scene.add(new T.HemisphereLight(0xffffff, 0xc9cff0, 1.5));
      const key = new T.DirectionalLight(0xffffff, 1.9); key.position.set(-3, 19, 7); key.castShadow = true;
      key.shadow.mapSize.set(1024, 1024); key.shadow.radius = 10; key.shadow.blurSamples = 16; key.shadow.bias = -0.0004; key.shadow.normalBias = 0.04;
      const sc = key.shadow.camera; sc.left = -9; sc.right = 9; sc.top = 12; sc.bottom = -6; sc.near = 1; sc.far = 40; scene.add(key);
      const fill = new T.DirectionalLight(0xffffff, 0.55); fill.position.set(9, 5, 4); scene.add(fill);
      const top = kind === 'rabbit' ? 9.4 : 8.6, half = kind === 'rabbit' ? 7.4 : 6.9, asp = W / Hh;
      const cam = new T.OrthographicCamera(-half * asp, half * asp, half, -half, 0.1, 100);
      cam.position.set(20, 16.6 + top / 2 - 1, 20); cam.lookAt(0, top / 2 - 1.2, 0);
      const draw = () => { if (!gone) r.render(scene, cam); };
      // it is built before your eyes, a stage at a time (base, what it stands on, body, head, parts), each piece
      // landing from above; after that it moves only under the hand
      const still = built || (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      const REST = 0.4, GAP = 260, LAND = 460, pieces = fig.children as Three[]; let raf = 0;
      pivot.rotation.y = REST;
      const place = (ms: number) => {
        let busy = false;
        pieces.forEach((m) => {
          const k = Math.min(1, Math.max(0, (ms - m.userData.stage * GAP) / LAND)), back = 1 + 2.2 * Math.pow(k - 1, 3) + 1.2 * Math.pow(k - 1, 2);
          m.visible = k > 0; m.position.y = m.userData.rest + (1 - back) * 5; if (k < 1) busy = true;
        });
        return busy;
      };
      if (still) { place(1e9); draw(); } else {
        const t0 = performance.now();
        const tick = () => { const busy = place(performance.now() - t0); draw(); if (busy && !gone) raf = requestAnimationFrame(tick); };
        raf = requestAnimationFrame(tick);
      }
      let from: number | null = null, at = 0, moved = 0;
      const down = (e: PointerEvent) => { from = e.clientX; moved = 0; at = pivot.rotation.y; r.domElement.setPointerCapture(e.pointerId); r.domElement.style.cursor = 'grabbing'; };
      const move = (e: PointerEvent) => { if (from == null) return; moved = Math.max(moved, Math.abs(e.clientX - from)); pivot.rotation.y = at + (e.clientX - from) * 0.012; draw(); };
      const up = () => { from = null; r.domElement.style.cursor = 'grab'; };
      const cv = r.domElement as HTMLCanvasElement;
      // a turn of the figure is not a press of what it stands in
      cv.addEventListener('click', (e) => { if (moved > 4) { e.stopPropagation(); e.preventDefault(); } }, true);
      cv.addEventListener('pointerdown', down); cv.addEventListener('pointermove', move); cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', up);
      stop = () => {
        cancelAnimationFrame(raf); cv.remove();
        // the figure's own geometry, materials and pictures, then the context itself, at once rather than at the next
        // garbage collection
        scene.traverse((m: Three) => {
          m.geometry?.dispose?.();
          (Array.isArray(m.material) ? m.material : m.material ? [m.material] : []).forEach((x: Three) => { x.map?.dispose?.(); x.dispose?.(); });
        });
        r.dispose(); r.forceContextLoss?.();
      };
    }).catch(() => { if (!gone) fail.current(); });
    return () => { gone = true; stop(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `drawn` stands for the tower's parts (tw holds the object)
  }, [drawn, kind, wordmark, built]);
  return <div ref={host} className="fig3d" role="img" aria-label={label} />;
}
