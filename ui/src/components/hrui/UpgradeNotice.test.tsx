/** @jest-environment jsdom */
// The version in the account menu, and the upgrade notice: a bar only when a newer version is out, put away for that
// version alone, and one command to copy.
import { readFileSync } from 'fs';
import { join } from 'path';
import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { UPGRADE, UpgradeBar, UpgradeSheet, useVersions, VersionRow } from './UpgradeNotice';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root; let el: HTMLElement;
function Page() {
  const v = useVersions();
  const [open, setOpen] = useState(false);
  return (<>
    <UpgradeBar versions={v} onUpgrade={() => setOpen(true)} />
    <VersionRow versions={v} onUpgrade={() => setOpen(true)} />
    {open && v?.latest ? <UpgradeSheet version={v.latest} onClose={() => setOpen(false)} /> : null}
  </>);
}
const out = (latest: string) => ({ current: '0.47.12', latest, newer: true });
const settle = async () => { for (let i = 0; i < 6; i++) await act(async () => { await Promise.resolve(); }); };
async function show(answer: unknown, ok = true) {
  global.fetch = jest.fn(() => Promise.resolve({ ok, json: async () => answer })) as unknown as typeof fetch;
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<Page />); });
  await settle();
}
const gone = () => { act(() => root.unmount()); el.remove(); };
const bar = () => document.querySelector('.up-bar');
const press = (sel: string) => act(async () => { (document.querySelector(sel) as HTMLButtonElement).click(); });
beforeEach(() => localStorage.clear());
afterEach(() => { gone(); document.body.innerHTML = ''; });

test('the bar names the new version and the one running', async () => {
  await show(out('0.47.13'));
  expect(bar()?.querySelector('p')?.textContent).toBe('HarnessRouter 0.47.13 is available You have 0.47.12');
});

test.each([[{ current: '0.47.12', latest: '0.47.12', newer: false }, true], [{ current: '0.47.12', latest: null, newer: false }, true], [{ detail: 'no' }, false]])('no newer version, or no answer: no bar (%j)', async (answer, ok) => {
  await show(answer, ok);
  expect(bar()).toBeNull();
});

test('closed: away for that version, back for the next one', async () => {
  await show(out('0.47.13'));
  await press('.up-bar [aria-label="Close"]');
  expect(bar()).toBeNull();
  gone();
  await show(out('0.47.13'));
  expect(bar()).toBeNull();
  gone();
  await show(out('0.47.14'));
  expect(bar()).toBeTruthy();
});

test.each([
  [{ current: '0.47.12', latest: '0.47.12', newer: false }, 'Version 0.47.12Latest'],
  [{ current: '0.47.12', latest: null, newer: false }, 'Version 0.47.12'],
  [{ current: 'dev', latest: null, newer: false }, 'Version dev'],
  [out('0.47.13'), 'Version 0.47.12Upgrade to 0.47.13'],
])('the menu line for %j', async (answer, text) => {
  await show(answer);
  expect(document.querySelector('.up-row')?.textContent).toBe(text);
});

test('the menu line opens the command, the bar closed or not', async () => {
  await show(out('0.47.13'));
  await press('.up-bar [aria-label="Close"]');
  await press('button.up-row');
  expect(document.querySelector('.up-sheet h3')?.textContent).toBe('Upgrade to 0.47.13');
});

test('Upgrade opens one command, and Copy copies it', async () => {
  const writeText = jest.fn(() => Promise.resolve());
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  await show(out('0.47.13'));
  await press('.up-bar .btn');
  expect(document.querySelector('.up-sheet h3')?.textContent).toBe('Upgrade to 0.47.13');
  expect(document.querySelectorAll('.up-sheet pre')).toHaveLength(1);
  await press('.up-sheet .del-act .btn');
  expect(writeText).toHaveBeenCalledWith(UPGRADE);
  expect(document.querySelector('.up-sheet .del-act .btn')?.textContent).toBe('Copied');
});

test('a browser that will not copy: the command is selected, and that is said', async () => {
  Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
  await show(out('0.47.13'));
  await press('.up-bar .btn');
  await press('.up-sheet .del-act .btn');
  expect(window.getSelection()?.toString()).toBe(UPGRADE);
  expect(document.querySelector('.up-sel')?.textContent).toBe('Selected. Press Cmd or Ctrl + C.');
});

test('the command starts the container the way the README does', () => {
  const run = UPGRADE.slice(UPGRADE.indexOf('docker run'));
  expect(readFileSync(join(process.cwd(), '..', 'README.md'), 'utf8')).toContain(run);
});
