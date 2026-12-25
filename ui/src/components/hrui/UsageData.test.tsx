/** @jest-environment jsdom */
// The notice: closing it is no answer, each button is one, and a refusal says so. The sheet: who decides, and the ID before it goes.
import type { Root } from 'react-dom/client';
let act: (f: () => unknown) => Promise<void>;        // of the React the freshly loaded component uses
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
const ID = '6f1f1b0e-0000-4000-8000-000000000000';
let view: any; let puts: any[]; let ok = true; let root: Root;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
const byText = (t: string) => [...document.querySelectorAll('button')].find((b) => b.textContent === t) as HTMLButtonElement;
const click = async (b: Element) => { await act(async () => { b.dispatchEvent(new MouseEvent('click', { bubbles: true })); }); await flush(); };

async function show(name: 'UsageNotice' | 'UsageSheet', v: any) {
  view = { state: 'ask', controlled_by: '', preview: false, install_id: '', next: { install_id: '', tasks: { completed: 3 } }, last: null, ...v };
  puts = []; ok = true;
  jest.resetModules();
  global.fetch = jest.fn(async (_u: string, o: any = {}) => {
    if (o.method === 'PUT') { puts.push(JSON.parse(o.body)); if (ok) view = { ...view, state: puts.at(-1).on ? 'on' : 'off', install_id: puts.at(-1).on ? ID : '' }; }
    return { ok: o.method ? ok : true, json: async () => view };
  }) as any;
  document.body.innerHTML = '<div id="hrui"><div id="m"></div></div>';
  const React2 = require('react'); act = React2.act; const { createRoot: cr } = require('react-dom/client');
  const M = require('./UsageData');
  root = cr(document.getElementById('m')!);
  await act(async () => { root.render(React2.createElement(M[name], { onClose: () => {} })); });
  await flush();
}
afterEach(async () => { await act(async () => root.unmount()); });

test('the notice asks, shows the summary, and closing it answers nothing', async () => {
  await show('UsageNotice', {});
  expect(document.querySelector('[role=dialog]')!.textContent).toContain('no names and no content');
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });       // the sheet takes the focus in the next frame
  expect(document.activeElement).toBe(document.querySelector('[role=dialog]'));        // a stray Enter answers nothing
  await click(byText('See exactly what is sent'));
  expect(document.querySelector('.ud-pre')!.textContent).toContain('"completed": 3');
  await click(document.querySelector('[aria-label=Close]')!);
  expect(document.querySelector('[role=dialog]')).toBeNull();
  expect(puts).toEqual([]);
});

test.each([['OK', true], ['Turn off', false]])('%s is an answer', async (label, on) => {
  await show('UsageNotice', {});
  await click(byText(label as string));
  expect(puts).toEqual([{ on }]);
  expect(document.querySelector('[role=dialog]')).toBeNull();
});

test('an answer that was not kept is said, and the notice stays', async () => {
  await show('UsageNotice', {});
  ok = false;
  await click(byText('OK'));
  expect(document.querySelector('[role=alert]')!.textContent).toContain('could not be saved');
});

test.each(['on', 'off'])('no notice when the state is %s', async (state) => {
  await show('UsageNotice', { state });
  expect(document.querySelector('[role=dialog]')).toBeNull();
});

test('turning it off shows the install ID first, and only then asks the server', async () => {
  await show('UsageSheet', { state: 'on', install_id: ID });
  await click(document.querySelector('[role=switch]')!);
  expect(puts).toEqual([]);
  expect((document.getElementById('udId') as HTMLInputElement).value).toBe(ID);
  await click(byText('Turn off'));
  expect(puts).toEqual([{ on: false }]);
  expect(document.querySelector('[role=switch]')!.getAttribute('aria-checked')).toBe('false');
});

test('a variable that decides is named and the switch is closed', async () => {
  await show('UsageSheet', { state: 'off', controlled_by: 'DO_NOT_TRACK' });
  expect(document.getElementById('udState')!.textContent).toBe('Off. DO_NOT_TRACK decides this.');
  expect((document.querySelector('[role=switch]') as HTMLButtonElement).disabled).toBe(true);
});
