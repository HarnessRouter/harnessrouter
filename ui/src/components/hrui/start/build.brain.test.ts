// New setup on a GPT-Live voice model (Richard 12-18): a Realtime setup saved on a voice model that only speaks and
// listens is given the first brain model this instance offers for it, so it can take calls at once (a call on it with
// none is refused). New setup asks nothing more for it. The server's build saves the setup; the console then writes the
// brain in one update. A preset demo saved here sends it with its create. A setup that thinks for itself, one that
// already has a brain, and an instance with none set up are left as saved, and a brain that cannot be written never
// fails the build (its Settings offer the choice).
jest.mock('@/lib/harness', () => ({
  createCustom: jest.fn(), getCustom: jest.fn(), listCustom: jest.fn(), saveCustom: jest.fn(), firstBrainFor: jest.fn(),
}));
jest.mock('@/lib/plugs', () => ({ setHarnessPlugs: jest.fn() }));
jest.mock('@/lib/workspace', () => ({ getCurrentWorkspaceRef: () => ({ id: 'ws_1' }) }));
jest.mock('@/lib/analytics', () => ({ track: jest.fn() }));
jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('./compose', () => ({ ...jest.requireActual('./compose'), startServerBuild: jest.fn(), readServerBuild: jest.fn() }));
jest.mock('./replay', () => ({ ...jest.requireActual('./replay'), loadRecording: jest.fn() }));

import { createCustom, firstBrainFor, getCustom, listCustom, saveCustom } from '@/lib/harness';
import { resumeBuild, startBuild, type Build, type BuildInput } from './build';
import { readServerBuild, startServerBuild } from './compose';
import { DEMOS } from './demos';
import { loadRecording, type RecordedRun } from './replay';
import { seededSetup } from './seed';

const start = startServerBuild as jest.Mock;
const read = readServerBuild as jest.Mock;
const create = createCustom as jest.Mock;
const get = getCustom as jest.Mock;
const save = saveCustom as jest.Mock;
const brainOf = firstBrainFor as jest.Mock;
const rec = loadRecording as jest.Mock;

const CFG = {
  name: 'Front desk', instructions: 'Answer the phone for the clinic and book visits.', exampleTask: 'Book me in for Tuesday.',
  base: 'realtime', baseName: 'Realtime Harness', model: 'gpt-live-1.2', skills: [], plugins: [], connectionsNeeded: [],
};
const saved = { key: 'k', status: 'saved', step: '', setupId: 'chrn_live', config: CFG, attached: {}, reason: '' };
const IN: BuildInput = { job: 'Answer the phone for the clinic and book visits.', base: 'realtime', model: 'gpt-live-1.2', baseName: 'Realtime Harness',
  demo: null, pick: { baseName: 'Realtime Harness', model: 'gpt-live-1.2' } };
const RECORD = { id: 'chrn_live', name: 'Front desk', base: 'realtime', defaultModel: 'gpt-live-1.2', brainModel: null, systemPrompt: '', mcpServers: [], skills: [], createdAt: 1 };

async function settle(key: string): Promise<Build> {
  for (let i = 0; i < 40; i++) await new Promise((r) => setTimeout(r, 0));
  return resumeBuild(key) as Build;
}
async function built(): Promise<Build> {
  start.mockResolvedValue(saved);
  const b = startBuild(IN);
  resumeBuild(b.key);
  return settle(b.key);
}

beforeEach(() => {
  [start, read, create, get, save, brainOf, rec, listCustom as jest.Mock].forEach((m) => m.mockReset());
  rec.mockResolvedValue(null);
  (listCustom as jest.Mock).mockResolvedValue([]);
  get.mockResolvedValue(RECORD);
  // the catalog (lib/harness firstBrainFor): the first brain offered for a GPT-Live model on the Realtime base, else none
  brainOf.mockImplementation(async (base: string, model: string) => (base === 'realtime' && model.startsWith('gpt-live') ? 'gpt-6.1-sol' : ''));
  save.mockImplementation(async (h) => h);
});

test('a Realtime setup the server saved on a GPT-Live model with no brain is given the first one offered, in one update', async () => {
  const end = await built();
  expect(brainOf).toHaveBeenCalledWith('realtime', 'gpt-live-1.2', '');
  expect(save).toHaveBeenCalledTimes(1);
  expect(save).toHaveBeenCalledWith({ ...RECORD, brainModel: 'gpt-6.1-sol' });
  expect(end).toMatchObject({ phase: 'done', id: 'chrn_live' });
  // the setup's page opens on the record with its brain
  expect(seededSetup('chrn_live')?.h).toMatchObject({ brainModel: 'gpt-6.1-sol' });
});

test('one saved on the base’s default model asks for that model’s brain', async () => {
  get.mockResolvedValue({ ...RECORD, defaultModel: '' });
  await built();
  expect(brainOf).toHaveBeenCalledWith('realtime', '', '');
});

test('one that already has a brain, one that thinks for itself, and an instance with none set up are left as saved', async () => {
  get.mockResolvedValue({ ...RECORD, brainModel: 'claude-sonnet-5.5' });
  await built();
  expect(save).not.toHaveBeenCalled();
  get.mockResolvedValue({ ...RECORD, defaultModel: 'gpt-realtime-2.1' });
  await built();
  expect(save).not.toHaveBeenCalled();
  brainOf.mockResolvedValue('');
  get.mockResolvedValue(RECORD);
  await built();
  expect(save).not.toHaveBeenCalled();
});

test('a brain that cannot be written, or a catalog that cannot be read, never fails the build', async () => {
  save.mockRejectedValue(Object.assign(new Error('That brain model is not offered on this instance.'), { param: 'brain_model' }));
  expect(await built()).toMatchObject({ phase: 'done', id: 'chrn_live' });
  expect(seededSetup('chrn_live')?.h).toMatchObject({ brainModel: null });
  save.mockReset();
  brainOf.mockRejectedValue(new Error('offline'));
  expect(await built()).toMatchObject({ phase: 'done', id: 'chrn_live' });
  expect(save).not.toHaveBeenCalled();
});

test('a preset demo saved here sends its brain with its create, when its model takes one', async () => {
  const RUN = {
    demo: 0, ranAt: 1792378362430, base: 'hermes', model: 'gpt-5.4', request: 'A matte black ceramic mug.', durMs: 7000, status: 'completed',
    events: [{ t: 0, ev: { type: 'response.created' } }], files: [],
    template: { demo: 0, name: 'Product images', base: 'hermes', model: 'gpt-5.4', instructions: DEMOS[0].instr, skills: [], plugins: [] },
  } as unknown as RecordedRun;
  const DEMO_IN: BuildInput = { job: DEMOS[0].instr, base: 'hermes', model: 'gpt-5.4', baseName: 'Hermes', demo: 0, pick: { baseName: 'Hermes', model: 'gpt-5.4' } };
  rec.mockResolvedValue(RUN);
  create.mockResolvedValue({ id: 'chrn_demo', name: 'Product images', base: 'hermes' });
  let b = startBuild(DEMO_IN);
  resumeBuild(b.key);
  await settle(b.key);
  expect(brainOf).toHaveBeenCalledWith('hermes', 'gpt-5.4', '');
  expect(create.mock.calls[0][0]).not.toHaveProperty('brainModel');            // a model that thinks for itself
  // the same create on a model the catalog gives a brain to sends it
  brainOf.mockResolvedValue('gpt-6.1-sol');
  create.mockClear();
  b = startBuild(DEMO_IN);
  resumeBuild(b.key);
  await settle(b.key);
  expect(create.mock.calls[0][0]).toMatchObject({ base: 'hermes', defaultModel: 'gpt-5.4', brainModel: 'gpt-6.1-sol' });
});

test('the brain chosen in New setup is the one asked for, wherever the setup is saved', async () => {
  start.mockResolvedValue(saved);
  const b = startBuild({ ...IN, brain: 'brain-b' });
  resumeBuild(b.key);
  await settle(b.key);
  expect(brainOf).toHaveBeenCalledWith('realtime', 'gpt-live-1.2', 'brain-b');
});
