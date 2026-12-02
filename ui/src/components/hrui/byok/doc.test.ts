// The routing document's save (PUT /v1/admin/integrations): what the server tried before it saved comes back, and its
// reason reads as a sentence without the server's own prefix.
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/chat', () => ({ authHeaders: () => ({}) }));

import { harnessFetch } from '@/lib/hfetch';
import { putDoc, reasonOf } from './doc';

const fetchMock = harnessFetch as unknown as jest.Mock;
const answer = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body });

test('a save answers what was tried', async () => {
  const tests = [{ connection: 'default', provider: 'OpenAI', result: 'ok', model: 'gpt-5.4-mini', refused_models: [] }];
  fetchMock.mockResolvedValueOnce(answer(200, { ok: true, integrations: [], model_map: {}, key_tests: tests }));
  expect(await putDoc({ integrations: [] })).toEqual({ ok: true, tests });
  fetchMock.mockResolvedValueOnce(answer(200, { ok: true }));            // a server from before the tries
  expect(await putDoc({ integrations: [] })).toEqual({ ok: true, tests: [] });
});

test('a refused save answers the server\'s reason', async () => {
  fetchMock.mockResolvedValueOnce(answer(400, { detail: "integration 'mine': your TokenRouter key was accepted, but ..." }));
  expect(await putDoc({ integrations: [] })).toEqual({ ok: false, detail: "integration 'mine': your TokenRouter key was accepted, but ..." });
});

test('the reason reads as a sentence, without the server\'s prefix', () => {
  expect(reasonOf("integration 'key 2': your OpenAI key didn't work when we tried it: 401.")).toBe("Your OpenAI key didn't work when we tried it: 401.");
  expect(reasonOf("model 'gpt-5.5' maps to unknown integration 'x'")).toBe("Model 'gpt-5.5' maps to unknown integration 'x'");
  expect(reasonOf('')).toBe('');
});
