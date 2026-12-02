/** @jest-environment jsdom */
// A key saved here is tried once with a tiny request to its vendor: the form says so, and its save reads "Testing key…"
// while it runs. A connection that cannot be tried (AWS Bedrock, a Microsoft Entra sign-in) just saves. A refused key's
// reason shows under the form, without the server's prefix and never with the key.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/chat', () => ({ authHeaders: () => ({}) }));
jest.mock('@/lib/harness', () => ({ OOB: [] }));

import type { CatalogEntry, Doc } from './doc';
import { KeyForm } from './KeyForm';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | null = null;
let el: HTMLElement;
afterEach(() => { if (root) { const r = root; act(() => r.unmount()); el.remove(); root = null; } });

const openai: CatalogEntry = { id: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1', fields: [], secret: 'api_key',
  secret_label: 'API Key', models: [{ canonical: 'gpt-5.4-mini', provider_id: 'gpt-5.4-mini' }], backends: ['codex'] };
const bedrock: CatalogEntry = { id: 'bedrock', label: 'AWS Bedrock', base_url: null, fields: [{ key: 'aws_region', label: 'AWS Region' }],
  secret: 'aws_bearer_token', secret_label: 'API Key (bearer token)', models: [], backends: ['claude'] };
const doc: Doc = { integrations: [], model_map: {}, providers: ['openai', 'bedrock'], catalog: [openai, bedrock] };

async function show(meta: CatalogEntry, name: string, onSubmit: jest.Mock, busy = false) {
  el = document.createElement('div');
  document.body.appendChild(el);
  const r = createRoot(el);
  root = r;
  await act(async () => { r.render(<KeyForm meta={meta} name={name} doc={doc} busy={busy} onCancel={jest.fn()} onSubmit={onSubmit} />); });
}

const primary = () => el.querySelector('.sheet-actions .btn.primary') as HTMLButtonElement;

function type(input: HTMLInputElement, value: string) {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  act(() => { set?.call(input, value); input.dispatchEvent(new Event('input', { bubbles: true })); });
}

test('a key that is tried says so, and its save reads "Testing key…" while it runs', async () => {
  await show(openai, 'OpenAI', jest.fn(), true);
  expect(primary().textContent).toBe('Testing key…');
  expect(el.textContent).toContain('Saving tries the key once with a tiny request to OpenAI, to check that it works and has credit.');
});

test('a connection that cannot be tried just saves', async () => {
  await show(bedrock, 'AWS Bedrock', jest.fn(), true);
  expect(primary().textContent).toBe('Saving');
  expect(el.textContent).not.toContain('Saving tries the key once');
});

test('a key its vendor refused shows the reason under the form, without the prefix or the key', async () => {
  const detail = "integration 'default': your OpenAI key didn't work when we tried it: invalid_api_key: Incorrect API key provided. "
    + 'Check that the key is complete and still active with OpenAI, and that your OpenAI account has credit, then save it again.';
  const onSubmit = jest.fn().mockResolvedValue({ ok: false, detail });
  await show(openai, 'OpenAI', onSubmit);
  const key = [...el.querySelectorAll('input')].find((i) => i.type === 'password' || /API Key/.test(i.getAttribute('aria-label') || '')) as HTMLInputElement
    || el.querySelectorAll('input')[el.querySelectorAll('input').length - 1] as HTMLInputElement;
  type(key, 'sk-not-a-real-key-000000');
  await act(async () => { primary().click(); });
  expect(onSubmit).toHaveBeenCalledTimes(1);
  const warn = el.querySelector('.keywarn[role="alert"]');
  expect(warn?.textContent).toBe(detail.replace("integration 'default': y", 'Y'));
  expect(warn?.textContent).not.toContain('sk-not-a-real-key');
});
