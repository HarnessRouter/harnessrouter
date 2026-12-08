/** @jest-environment jsdom */
// The agent figure is built again only when what it draws changes. A setup's row is drawn again on every read and
// task event with a new tower object of the same parts; each rebuild made a new WebGL context (a browser keeps about
// sixteen) and played the build again. Here the library cannot be had (no WebGL in jsdom), so every build that
// starts ends in onFail: counting those counts the builds.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { ghostTower } from '../tower';
import { Fig3D } from './Fig3D';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: Root;
let host: HTMLElement;
beforeEach(() => { host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

const settle = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

test('a new tower object with the same parts does not build the figure again; changed parts do', async () => {
  const fail = jest.fn();
  const t = ghostTower();
  act(() => root.render(<Fig3D tower={t} kind="cat" label="Tax prep agent" onFail={fail} />));
  await settle();
  expect(fail).toHaveBeenCalledTimes(1);
  // the same parts in a new object, as every draw of the row makes
  act(() => root.render(<Fig3D tower={JSON.parse(JSON.stringify(t))} kind="cat" label="Tax prep agent" onFail={fail} />));
  await settle();
  expect(fail).toHaveBeenCalledTimes(1);
  // a part added: built again
  act(() => root.render(<Fig3D tower={{ ...t, parts: { ...t.parts, skill: 1 } }} kind="cat" label="Tax prep agent" onFail={fail} />));
  await settle();
  expect(fail).toHaveBeenCalledTimes(2);
  expect(host.querySelector('.fig3d')?.getAttribute('aria-label')).toBe('Tax prep agent');
});
