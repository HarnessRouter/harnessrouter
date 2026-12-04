/** @jest-environment jsdom */
// A notice that must be read before going on: an alertdialog drawn as the confirm is (the same small sheet, title row,
// body and footer), its title row only the title and the close, and one button, which has the focus. The button, the
// close and Escape all close it.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { NoticeSheet } from './Sheet';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root; let el: HTMLElement;
const frame = () => act(async () => { await new Promise((r) => requestAnimationFrame(() => r(null))); });

async function show(onClose: () => void) {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => {
    root.render(<NoticeSheet id="n" title="Your OpenAI key wasn’t saved" body="Your OpenAI key didn't work when we tried it." actionLabel="Back to the key" onClose={onClose} />);
  });
  await frame();
}
afterEach(() => { act(() => root.unmount()); el.remove(); document.body.innerHTML = ''; });
const dialog = () => document.querySelector('[role="alertdialog"]') as HTMLElement;

test('an alertdialog in the small sheet, named by its title and described by its body', async () => {
  await show(jest.fn());
  const d = dialog();
  expect(d.getAttribute('aria-modal')).toBe('true');
  expect(d.classList.contains('sheet')).toBe(true);
  expect(d.classList.contains('small-sheet')).toBe(true);
  expect(document.getElementById(d.getAttribute('aria-labelledby') || '')?.textContent).toBe('Your OpenAI key wasn’t saved');
  expect(document.getElementById(d.getAttribute('aria-describedby') || '')?.textContent).toBe("Your OpenAI key didn't work when we tried it.");
});

test('the title row holds only the title and the close; the footer one button, which has the focus', async () => {
  await show(jest.fn());
  const top = dialog().querySelector('.sheet-top') as HTMLElement;
  expect([...top.querySelectorAll('h3, button, input, select, textarea')].map((x) => x.tagName)).toEqual(['H3', 'BUTTON']);
  expect(top.querySelector('button')?.getAttribute('aria-label')).toBe('Close');
  const buttons = dialog().querySelectorAll('.del-act button');
  expect(buttons).toHaveLength(1);
  expect(buttons[0].textContent).toBe('Back to the key');
  expect(buttons[0].className).toBe('btn primary');
  expect(document.activeElement).toBe(buttons[0]);
});

test('its button, its close and Escape each close it', async () => {
  const onClose = jest.fn();
  await show(onClose);
  await act(async () => { (dialog().querySelector('.del-act button') as HTMLButtonElement).click(); });
  await act(async () => { (dialog().querySelector('.sheet-top button') as HTMLButtonElement).click(); });
  await act(async () => { document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); });
  expect(onClose).toHaveBeenCalledTimes(3);
});
