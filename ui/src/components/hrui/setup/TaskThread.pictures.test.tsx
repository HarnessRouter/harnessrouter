/** @jest-environment jsdom */
// A picture in an answer stays where it is when the task's list of files comes again: it used to be taken down and read anew.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('react-markdown', () => ({
  __esModule: true, defaultUrlTransform: (v: string) => v,
  default: ({ children, components }: { children: string; components: { img: (p: { src: string; alt: string }) => import('react').ReactElement } }) => {
    const Img = components.img;
    return <>{[...children.matchAll(/!\[([^\]]*)\]\(([^)]*)\)/g)].map((m) => <Img key={m.index} alt={m[1]} src={m[2]} />)}</>;
  },
}));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => null }));
const read = jest.fn();
jest.mock('@/lib/chat', () => ({ fetchFileBlob: (u: string) => read(u) }));
import { Md } from './TaskThread';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root; let el: HTMLElement;
beforeEach(() => {
  read.mockReset().mockResolvedValue({ size: 6, text: async () => '<svg/>' });
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });
const draw = (produced?: string[], file = 'orbit.svg') => act(async () => {
  root.render(<Md text={`![The orbit](${file})`} sid="hsess_1" harnessId="chrn_1" produced={produced} onOpen={() => undefined} />);
});

test('the same picture is kept over new lists of files, and read once', async () => {
  await draw(['orbit.svg']);
  const shown = el.querySelector('img');
  expect(shown).not.toBeNull();
  await draw(['orbit.svg']);
  await draw(['orbit.svg', 'notes.md']);
  expect(el.querySelector('img')).toBe(shown);
  expect(read).toHaveBeenCalledTimes(1);
});

test('a picture named before it was written is read again once the list has it', async () => {
  read.mockRejectedValueOnce(new Error('404'));
  await draw([]);
  expect(el.querySelector('img')).toBeNull();
  await draw(['orbit.svg']);
  expect(el.querySelector('img')).not.toBeNull();
});

test('another file in its place never leaves the old picture there', async () => {
  await draw(['orbit.svg']);
  expect(el.querySelector('img')).not.toBeNull();
  read.mockRejectedValue(new Error('404'));
  await draw(['orbit.svg', 'later.svg'], 'later.svg');
  expect(el.querySelector('img')).toBeNull();
});
