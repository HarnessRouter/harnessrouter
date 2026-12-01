// With HR_TELEM_REPLACES_SEARCH, a harness that includes Telem has its base's own web search and page
// reading turned off on every task. The server names those tools on the harness's plugs read
// (tools_replaced); the Tools tab shows each of them off and says why, whatever the harness's own
// switch for it says, and every other tool exactly as before.
import type { BaseInfo, CustomHarness } from '@/lib/harness';
import { countOn, setupTools } from './setupParts';

const BASE = {
  id: 'claude-code', label: 'Claude Code', backend: 'claude', status: 'ok', systemPrompt: '', defaultModel: 'claude-opus-5.5', models: [],
  tools: ['Bash', 'Read', 'WebFetch', 'WebSearch'].map((name) => ({ name, label: name, enforcement: 'hard' })),
  builtinSkills: [], builtinSkillsEnumerable: true,
} as BaseInfo;
const setup = (o: Partial<CustomHarness> = {}) => ({
  id: 'chrn_t1', name: 'Researcher', base: 'claude-code', defaultModel: 'claude-opus-5.5', systemPrompt: '', skills: [], plugins: [], mcpServers: [], createdAt: 1, ...o,
}) as unknown as CustomHarness;
const state = (h: CustomHarness, replaced?: string[]) =>
  setupTools(h, BASE, 'all', replaced).map((x) => [x.name, x.on, x.kind === 'builtin' && !!x.replaced]);

test('the tools the server says Telem replaces are off and marked, the rest as the harness has them', () => {
  expect(state(setup({ disabledTools: ['Bash'] }), ['WebSearch', 'WebFetch'])).toEqual([
    ['Bash', false, false], ['Read', true, false], ['WebFetch', false, true], ['WebSearch', false, true]]);
  expect(countOn(setupTools(setup(), BASE, 'all', ['WebSearch', 'WebFetch']))).toBe(2);
});

test('only the ones named: a harness allowed only Telem’s fetch keeps its own search', () => {
  expect(state(setup(), ['WebFetch'])).toEqual([
    ['Bash', true, false], ['Read', true, false], ['WebFetch', false, true], ['WebSearch', true, false]]);
});

test('with nothing named (the setting off, or no Telem), every tool is as before', () => {
  expect(state(setup({ disabledTools: ['WebSearch'] }))).toEqual(state(setup({ disabledTools: ['WebSearch'] }), []));
  expect(state(setup({ disabledTools: ['WebSearch'] }))).toEqual([
    ['Bash', true, false], ['Read', true, false], ['WebFetch', true, false], ['WebSearch', false, false]]);
});
