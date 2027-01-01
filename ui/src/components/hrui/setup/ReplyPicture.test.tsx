/** @jest-environment jsdom */
// A picture an answer names is drawn in the answer, read with the sign-in; an SVG never gets an address of the console's own.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

const read = jest.fn();
jest.mock('@/lib/chat', () => ({ fetchFileBlob: (u: string) => read(u) }));
import { ReplyPicture } from './ReplyPicture';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root; let el: HTMLElement;
const object = jest.fn(() => 'blob:x');
beforeEach(() => {
  read.mockReset(); object.mockClear();
  Object.assign(URL, { createObjectURL: object, revokeObjectURL: jest.fn() });
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
});
afterEach(() => { act(() => root.unmount()); el.remove(); });
const draw = (path: string, onOpen?: () => void, sid = 'hsess_1') => act(async () => {
  root.render(<ReplyPicture sid={sid} path={path} alt="The orbit" onOpen={onOpen} />);
});
const blob = (text: string) => ({ size: text.length, text: async () => text });

test('a picture is read with the sign-in and opens the preview', async () => {
  read.mockResolvedValue(blob('png'));
  const onOpen = jest.fn();
  await draw('pictures/the orbit.png', onOpen);
  expect(read).toHaveBeenCalledWith('/api/harness/a/hsess_1/pictures/the%20orbit.png');
  expect(el.querySelector('img')?.getAttribute('src')).toBe('blob:x');
  expect(el.querySelector('img')?.getAttribute('alt')).toBe('The orbit');
  act(() => { el.querySelector('button')?.click(); });
  expect(onOpen).toHaveBeenCalledTimes(1);
});

test('an SVG is shown from a data address, never an object url', async () => {
  read.mockResolvedValue(blob('<svg/>'));
  await draw('d.svg');
  expect(el.querySelector('img')?.getAttribute('src')).toBe('data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E');
  expect(object).not.toHaveBeenCalled();
});

test('a picture that cannot be read leaves its description', async () => {
  read.mockRejectedValue(new Error('404'));
  await draw('d.png');
  expect(el.querySelector('img')).toBeNull();
  expect(el.textContent).toBe('The orbit');
});

test('a file that is not a picture is not read', async () => {
  await draw('notes.pdf');
  expect(read).not.toHaveBeenCalled();
  expect(el.textContent).toBe('The orbit');
});

test('another task with a file of the same name never shows this one\'s picture', async () => {
  read.mockResolvedValueOnce(blob('png'));
  await draw('orbit.png');
  expect(el.querySelector('img')).not.toBeNull();
  read.mockRejectedValueOnce(new Error('404'));
  await draw('orbit.png', undefined, 'hsess_2');
  expect(read).toHaveBeenLastCalledWith('/api/harness/a/hsess_2/orbit.png');
  expect(el.querySelector('img')).toBeNull();
  expect(el.textContent).toBe('The orbit');
});
