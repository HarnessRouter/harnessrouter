/** @jest-environment jsdom */
// The Next card under a new setup's first test (Richard, 2026-10-19: the "nx2" design). Your app (a
// brick still to build) and the setup by its own name (a built brick) at the two ends, the task going
// over and the result coming back between them, Connect your app under the wires. Its button opens the
// setup page's Connect your app sheet. Ported from the hosted console (PR #421); this edition is not the hosted
// service, so it never says Cloud, and it has no first-run tour.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import { ghostTower } from '../tower';
import { NextBar, OFFERED, SET_UP_APP_EVENT, WAYS } from './NextBar';
import { QrSheet } from './QrSheet';

// no WebGL here: the 3D figure says so at once, and the card keeps its SVG figure, which is what these tests read
jest.mock('./Fig3D', () => {
  const { useEffect } = jest.requireActual('react');
  return { figKind: () => 'robot', Fig3D: ({ onFail }: { onFail: () => void }) => { useEffect(() => { onFail(); }, [onFail]); return null; } };
});

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: Root;
let host: HTMLElement;

function show(name: string, id = 'chrn_a') {
  act(() => root.render(<NextBar id={id} name={name} />));
  return host.querySelector<HTMLElement>('.bs-next') as HTMLElement;
}

beforeEach(() => {
  // the console's root
  host = document.createElement('div');
  host.id = 'hrui';
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe('the Next card', () => {
  const rows = (card: HTMLElement) => Array.from(card.querySelectorAll<HTMLButtonElement>('.nx-ways .nx-way'));

  test('the way that exists at the left, its wire into one API, the harness by its own name at the right', () => {
    const card = show('Product images');
    expect(card.classList.contains('nx2')).toBe(true);
    expect(card.querySelector('.bs-nk')?.textContent).toBe('Next');
    expect(card.querySelector('.nx-t')?.textContent).toBe('Connect Product images');
    // WhatsApp / iMessage is not drawn while the service cannot make its QR codes: never a row to an empty code
    expect(OFFERED).toEqual(['code']);
    expect(WAYS.map((w) => w.k)).toEqual(['code', 'whatsapp']);
    expect(rows(card).map((w) => w.querySelector('b')?.textContent)).toEqual(['Coding agent / CLI']);
    expect(card.textContent).not.toMatch(/WhatsApp|iMessage|QR/);
    expect(card.querySelector('.nx-pick')?.classList.contains('one')).toBe(true);
    // each way wears the marks of what it is
    expect(Array.from(rows(card)[0].querySelectorAll('img')).map((i) => i.getAttribute('src'))).toEqual(['/logos/claude.png', '/logos/codex.png', '/logos/cursor.svg']);
    // one wire, straight, lit, and the one API it runs into
    expect(Array.from(card.querySelectorAll('.nx-wires path')).map((p) => [p.getAttribute('d'), p.getAttribute('class')])).toEqual([['M0 50 L100 50', 'on']]);
    expect(card.querySelector('.nx-wires .nx-api')?.textContent).toBe('One API');
    const setup = card.querySelector('.nx-setup') as HTMLElement;
    expect(setup.querySelector('b')?.textContent).toBe('Product images');
    expect(setup.querySelector('svg.iso.nx-b .bk.built')).not.toBeNull();
    expect(card.querySelector('.nx-note')?.textContent).toBe('Once connected, see and trace every task right here.');
    // no dash anywhere in its words
    expect(card.textContent).not.toMatch(/[-–—]/);
  });

  test('each row is its own button: no steps under the picture, the details are where the row opens', () => {
    const card = show('Product images', 'chrn_7');
    expect(card.querySelector('.nx-how, ol')).toBeNull();
    // a row is the button, with no word on it: its name, one line, a chevron
    expect(card.querySelector('.nx-go, .btn')).toBeNull();
    expect(rows(card).map((w) => w.querySelector('.nx-wt span')?.textContent)).toEqual(['Your coding agent builds your app']);
    rows(card).forEach((w) => expect(w.querySelector('svg.nx-chev')).not.toBeNull());
    // the way's wire is lit, under the pointer or the keyboard or not
    expect(rows(card)[0].classList.contains('on')).toBe(true);
    act(() => rows(card)[0].focus());
    expect(card.querySelectorAll('.nx-wires path.on')).toHaveLength(1);
    expect(card.querySelector('.nx-wires .nx-api')?.textContent).toBe('One API');
    expect(host.querySelector('.qr-sheet')).toBeNull();
  });

  test('the QR sheet, ready for the day the service makes the codes: a tab per app, the code’s place drawn empty', () => {
    const closed = jest.fn();
    act(() => root.render(<QrSheet name="Product images" onClose={closed} />));
    const sheet = host.querySelector('.qr-sheet') as HTMLElement;
    expect(sheet.querySelector('h3')?.textContent).toBe('Scan to connect Product images');
    const tabs = () => Array.from(sheet.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
    expect(tabs().map((t) => [t.textContent, t.getAttribute('aria-selected')])).toEqual([['WhatsApp', 'true'], ['iMessage', 'false']]);
    // each code's place is drawn empty and says so: never a made-up code
    const box = () => sheet.querySelector('.qr-box') as HTMLElement;
    expect(box().getAttribute('aria-label')).toBe('The WhatsApp QR code is not available yet');
    expect(box().querySelector('svg, img, canvas')).toBeNull();
    act(() => tabs()[1].click());
    expect(box().getAttribute('aria-label')).toBe('The iMessage QR code is not available yet');
    expect(Array.from(sheet.querySelectorAll('.qr-steps li')).map((li) => li.textContent)).toEqual(['1Scan the code with your phone’s camera', '2iMessage opens. Send a message', '3It runs your agent there']);
    act(() => (sheet.querySelector('.qr-foot button') as HTMLButtonElement).click());
    expect(closed).toHaveBeenCalled();
  });

  test('a screen reader hears what the picture shows, then the ways and the button as what they are', () => {
    const card = show('Product images');
    const group = card.querySelector('.nx-pick') as HTMLElement;
    expect(group.getAttribute('role')).toBe('group');
    expect(group.getAttribute('aria-label')).toBe('One way to connect. It sends its tasks to Product images, which runs them in HarnessRouter and sends the result back.');
    card.querySelectorAll('.nx-setup > *, .nx-wires').forEach((e) => expect(e.getAttribute('aria-hidden')).toBe('true'));
    // nothing to press is inside a picture, where it would be hidden with the picture's contents
    card.querySelectorAll('button, a').forEach((b) => expect(b.closest('[role="img"], [aria-hidden="true"]')).toBeNull());
  });

  test('given the harness’s tower, the right end is the harness standing as its agent, by an agent’s name', () => {
    act(() => root.render(<NextBar id="chrn_a" name="Product images" tower={ghostTower()} />));
    const setup = host.querySelector('.nx-setup') as HTMLElement;
    expect(setup.querySelector('svg.nx-b')).toBeNull();
    // no tower here: the Agent stack beside the page is the tower, and one is enough
    expect(setup.querySelector('button')).toBeNull();
    expect(setup.querySelector('b')?.textContent).toBe('Product images agent');
    // jsdom cannot draw the agent (no WebGL), so it falls back to the setup's own brick tower: real parts, never a
    // second drawing kept by hand
    expect(setup.querySelector('.fig3d')).toBeNull();
    expect(setup.querySelector('svg.iso')).not.toBeNull();
    // a name that already says agent is left as it is
    act(() => root.render(<NextBar id="chrn_a" name="Bookkeeping agent" tower={ghostTower()} />));
    expect(host.querySelector('.nx-setup b')?.textContent).toBe('Bookkeeping agent');
  });

  test('a long name is the setup’s own, whole in the sentence and the tooltip (the line ellipsizes)', () => {
    const long = 'Quarterly supplier invoice reconciliation for every regional office';
    const card = show(long);
    const b = card.querySelector('.nx-setup b') as HTMLElement;
    expect(b.textContent).toBe(long);
    expect(b.getAttribute('title')).toBe(long);
    expect(card.querySelector('.nx-pick')?.getAttribute('aria-label')).toContain(`sends its tasks to ${long},`);
  });

  test('Connect your app asks the harness’s page for its Connect your app sheet', () => {
    const heard = jest.fn();
    const on = (e: Event) => heard((e as CustomEvent).detail);
    window.addEventListener(SET_UP_APP_EVENT, on);
    try {
      const card = show('Product images', 'chrn_7');
      act(() => rows(card)[0].click());
      expect(heard).toHaveBeenCalledTimes(1);
      expect(heard).toHaveBeenCalledWith({ id: 'chrn_7' });
    } finally {
      window.removeEventListener(SET_UP_APP_EVENT, on);
    }
  });

  test('this edition is not the hosted service: no Cloud in its words, and no tour marks', () => {
    const card = show('Product images');
    expect(card.textContent).not.toContain('Cloud');
    expect(card.querySelector('[data-tour]')).toBeNull();
    expect(card.querySelector('.nx-pick')?.getAttribute('aria-label')).not.toContain('Cloud');
  });
});
