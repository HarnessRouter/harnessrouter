/** @jest-environment jsdom */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { ToastHost, toast, toastMs } from './toast';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

describe('toast', () => {
  it('a short line stays 2.6 s; a longer one longer, never more than 8 s', () => {
    expect(toastMs('Saved.')).toBe(2600);
    expect(toastMs('x'.repeat(40))).toBe(2600);
    const refusal = "Its plugin.json is not valid JSON. Expected ',' or '}' after property value in JSON at position 12 (line 1 column 13)";
    expect(toastMs(refusal)).toBe(2600 + 40 * (refusal.length - 40));
    expect(toastMs('x'.repeat(1000))).toBe(8000);
  });

  it('a long refusal is still on screen after 2.6 s, and gone after its own time', () => {
    jest.useFakeTimers();
    const el = document.createElement('div');
    document.body.appendChild(el);
    const root: Root = createRoot(el);
    act(() => { root.render(<ToastHost />); });
    const said = 'Its plugin.json is not valid JSON. Expected double-quoted property name in JSON at position 17 (line 3 column 1)';
    act(() => { toast(said); });
    const box = () => el.querySelector('.toast') as HTMLElement;
    expect(box().hidden).toBe(false);
    expect(box().textContent).toBe(said);
    act(() => { jest.advanceTimersByTime(2700); });
    expect(box().hidden).toBe(false);
    act(() => { jest.advanceTimersByTime(toastMs(said) - 2700 + 10); });
    expect(box().hidden).toBe(true);
    act(() => { root.unmount(); });
    el.remove();
    jest.useRealTimers();
  });

  it.each(['uac-composer', 'composer', 'savebar'])('stands above the %s where it would cover it, and in its own place otherwise', (cls) => {
    const el = document.createElement('div'); document.body.appendChild(el);
    const bar = document.createElement('div'); bar.className = cls; document.body.appendChild(bar);
    const rect = (top: number, bottom: number, left = 300, right = 900) => ({ top, bottom, left, right, height: bottom - top }) as DOMRect;
    let barAt = rect(640, 756);
    const spy = jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      return this === bar ? barAt : rect(706, 744, 500, 700);
    });
    const root: Root = createRoot(el);
    act(() => { root.render(<ToastHost />); });
    const place = (said: string) => { act(() => { toast(said); }); return (el.querySelector('.toast') as HTMLElement).style.bottom; };
    expect(place('Not sent.')).toBe(`${window.innerHeight - 640 + 8}px`);
    barAt = rect(300, 420);
    expect(place('Higher up.')).toBe('');
    barAt = rect(640, 756, 720, 1000);
    expect(place('Beside it.')).toBe('');
    barAt = rect(0, 0, 0, 0);
    expect(place('Not shown.')).toBe('');
    act(() => { root.unmount(); }); spy.mockRestore(); el.remove(); bar.remove();
  });

  it('goes up with a message box that grows while the line is shown', () => {
    let grown: () => void = () => {}; const gone = jest.fn();
    Object.assign(globalThis, { ResizeObserver: class { constructor(f: () => void) { grown = f; } observe() {} disconnect() { gone(); } } });
    const el = document.createElement('div'); document.body.appendChild(el);
    const bar = document.createElement('div'); bar.className = 'uac-composer'; document.body.appendChild(bar);
    let top = 700;
    const spy = jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      return (this === bar ? { top, bottom: 756, left: 300, right: 900, height: 756 - top } : { top: 706, bottom: 744, left: 500, right: 700, height: 38 }) as DOMRect;
    });
    const root: Root = createRoot(el);
    act(() => { root.render(<ToastHost />); });
    act(() => { toast('Not sent.'); });
    const bottom = () => (el.querySelector('.toast') as HTMLElement).style.bottom;
    expect(bottom()).toBe(`${window.innerHeight - 700 + 8}px`);
    top = 560; grown();
    expect(bottom()).toBe(`${window.innerHeight - 560 + 8}px`);
    act(() => { root.unmount(); });
    expect(gone).toHaveBeenCalledTimes(1);
    spy.mockRestore(); el.remove(); bar.remove(); Reflect.deleteProperty(globalThis, 'ResizeObserver');
  });
});
