/** @jest-environment jsdom */
// "Your agent is assembled" on Start: the tower is built in order, the agent harness first, and nothing above
// HarnessRouter's layer is ever built by it.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { AssembledPanel, AssembledStrip, LAYER_STEP, PARTS_STEP, assembledAt, lastStep, useAssembly } from './Assembled';

describe('assembledAt', () => {
  test('at the start nothing is built and the agent harness is next', () => {
    const { tower } = assembledAt('Hermes', 'gpt-6.1-sol', 0);
    expect(tower.st['b-runtime']).toBe('next');
    expect(Object.values(tower.st).filter((v) => v === 'built')).toHaveLength(0);
  });
  test('the bricks are built in order: agent harness, model, instructions, then HarnessRouter’s layer', () => {
    const built = (n: number) => Object.entries(assembledAt('Hermes', 'gpt-6.1-sol', n).tower.st).filter(([, v]) => v === 'built').map(([k]) => k);
    expect(built(1)).toEqual(['b-runtime']);
    expect(built(2)).toEqual(['b-runtime', 'model']);
    expect(built(3)).toEqual(['b-runtime', 'model', 'task']);
    // this edition's HarnessRouter layer (tower.ts): its own blocks, which have no Trace one
    expect(built(LAYER_STEP)).toEqual(expect.arrayContaining(['backend', 'b-sandbox', 'b-orch']));
  });
  test('the app is never connected, nothing is live, and no optional part is added', () => {
    const { tower } = assembledAt('Hermes', 'gpt-6.1-sol', LAYER_STEP);
    expect(tower.st.product).toBeUndefined();
    expect(tower.st.live).toBeUndefined();
    expect(Object.values(tower.parts).every((n) => n === 0)).toBe(true);
  });
  test('it carries the names it is given, and no others', () => {
    const { tower } = assembledAt('Claude Code', 'claude-sonnet-4.6', 2);
    expect([tower.harness, tower.model]).toEqual(['Claude Code', 'claude-sonnet-4.6']);
  });
});

describe('in the box', () => {
  // no WebGL here: the 3D figure says so at once, and the panel keeps its tower, which is what these tests read
jest.mock('./Fig3D', () => {
  const { useEffect } = jest.requireActual('react');
  return { figKind: () => 'cat', Fig3D: ({ onFail }: { onFail: () => void }) => { useEffect(() => { onFail(); }, [onFail]); return null; } };
});

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  let root: Root, el: HTMLDivElement;
  const realMM = window.matchMedia;
  beforeEach(() => { el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el); });
  afterEach(() => { act(() => root.unmount()); el.remove(); window.matchMedia = realMM; });

  test('the panel names the bricks built so far, and never the instructions: they are the sentence beside it', async () => {
    const draw = (step: number) => act(async () => { root.render(<AssembledPanel harness="Hermes" model="gpt-6.1-sol" step={step} />); });
    await draw(2);
    const chips = () => Array.from(el.querySelectorAll('.sg-asm-pb .sg-asm-c')).map((c) => [c.textContent, c.classList.contains('on')]);
    expect(el.querySelector('.sg-asm-sl')?.textContent).toBe('Assembling your agent');
    // HarnessRouter is not a name in the list: it is what the agent stands on
    expect(chips()).toEqual([['Hermes', true], ['gpt-6.1-sol', true]]);
    expect(el.querySelector('.sg-asm-pb ul')?.textContent).toBe('Hermesgpt-6.1-sol');
    expect(el.querySelector('.sg-asm-pt svg')).not.toBeNull();
    await draw(LAYER_STEP);
    expect(chips().every((c) => c[1])).toBe(true);
    // whole, it is called what it is: the person's agent
    expect(el.querySelector('.sg-asm-sl')?.textContent).toBe('Your agent is assembled');
    expect(el.querySelector('.sg-asm-p')?.getAttribute('aria-label')).toBe('Your agent is assembled: Hermes, gpt-6.1-sol');
    // the app is never drawn as built (this edition's tower has no app brick at all)
    expect(el.querySelector('[data-tw="product"].built')).toBeNull();
  });

  test('nothing is listed that the agent does not have: no kinds to add later', async () => {
    await act(async () => { root.render(<AssembledPanel harness="Hermes" model="gpt-6.1-sol" step={LAYER_STEP} added={{ skill: [], plugin: [] }} />); });
    expect(el.querySelector('.sg-asm-later')).toBeNull();
    expect(el.textContent).not.toContain('Add later');
    expect(el.querySelectorAll('.sg-asm-pb li')).toHaveLength(2);
  });

  test('a setup’s own skill stands on the tower and is named, and its kind is no longer one to add', async () => {
    const added = { skill: ['Fernhill help center'], plugin: [] };
    expect(lastStep(added)).toBe(PARTS_STEP);
    expect(lastStep({ skill: [], plugin: [] })).toBe(LAYER_STEP);
    const draw = (step: number) => act(async () => { root.render(<AssembledPanel harness="DeepSeek Harness" model="deepseek-v4-pro" step={step} added={added} />); });
    await draw(LAYER_STEP);
    const chip = () => el.querySelector('.sg-asm-pb ul .sg-asm-c.f-skill');
    expect(chip()?.textContent).toBe('Skill · Fernhill help center');
    expect(chip()?.classList.contains('on')).toBe(false);
    expect(el.querySelector('.sg-asm-sl')?.textContent).toBe('Assembling your agent');   // its own skill has not landed yet
    expect(assembledAt('DeepSeek Harness', 'deepseek-v4-pro', LAYER_STEP, added).tower.parts.skill).toBe(0);
    await draw(PARTS_STEP);
    expect(chip()?.classList.contains('on')).toBe(true);
    expect(el.querySelector('[data-tw="skill"]')?.classList.contains('built')).toBe(true);
    expect(assembledAt('DeepSeek Harness', 'deepseek-v4-pro', PARTS_STEP, added).tower.parts).toEqual({ skill: 1, plugin: 0, mcp: 0, env: 0, memory: 0 });
  });

  test('the one line for a narrow box carries the same names', async () => {
    await act(async () => { root.render(<AssembledStrip harness="Hermes" model="gpt-6.1-sol" step={1} />); });
    expect(Array.from(el.querySelectorAll('.sg-asm-s .sg-asm-c')).map((c) => [c.textContent, c.classList.contains('on')])).toEqual([['Hermes', true], ['gpt-6.1-sol', false], ['HarnessRouter', false]]);
  });

  test('the stack is whole at once under reduced motion, and starts again for another job', async () => {
    window.matchMedia = ((q: string) => ({ matches: q.includes('reduce'), media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
    function Probe({ what }: { what: string | null }) { return <i>{useAssembly(what)}</i>; }
    await act(async () => { root.render(<Probe what="0" />); });
    await act(async () => { await Promise.resolve(); });
    expect(el.textContent).toBe(String(LAYER_STEP));
    await act(async () => { root.render(<Probe what="1" />); });
    await act(async () => { await Promise.resolve(); });
    expect(el.textContent).toBe(String(LAYER_STEP));
    await act(async () => { root.render(<Probe what={null} />); });
    expect(el.textContent).toBe('0');
  });
});
