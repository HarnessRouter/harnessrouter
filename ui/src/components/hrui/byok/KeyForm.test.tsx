/** @jest-environment jsdom */
// A key saved here is tried once with a tiny request to its vendor, every provider's (AWS Bedrock and Qoder too): the
// form says so, and its save reads "Testing key…" while it runs. A Microsoft Entra sign-in and a custom endpoint in
// Anthropic's format just save. A refused key opens a notice with the reason, without the server's prefix and never
// with the key; closing it goes back to the key, kept and selected.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

jest.mock('../toast', () => ({ toast: jest.fn() }));
jest.mock('@/lib/hfetch', () => ({ harnessFetch: jest.fn() }));
jest.mock('@/lib/chat', () => ({ authHeaders: () => ({}) }));
jest.mock('@/lib/harness', () => ({ OOB: [] }));

import type { CatalogEntry, Doc, Integration } from './doc';
import { KeyForm } from './KeyForm';

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | null = null;
let el: HTMLElement;
afterEach(() => { if (root) { const r = root; act(() => r.unmount()); el.remove(); root = null; } document.body.innerHTML = ''; });

const openai: CatalogEntry = { id: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1', fields: [], secret: 'api_key',
  secret_label: 'API Key', models: [{ canonical: 'gpt-5.4-mini', provider_id: 'gpt-5.4-mini' }], backends: ['codex'] };
const bedrock: CatalogEntry = { id: 'bedrock', label: 'AWS Bedrock', base_url: null, fields: [{ key: 'aws_region', label: 'AWS Region' }],
  secret: 'aws_bearer_token', secret_label: 'API Key (bearer token)', models: [], backends: ['claude'] };
const qoder: CatalogEntry = { id: 'qoder', label: 'Qoder', base_url: 'https://api.qoder.example', fields: [], secret: 'api_key',
  secret_label: 'Access token (PAT or SAT)', models: [], backends: ['qoder'] };
const azure: CatalogEntry = { id: 'azure-foundry', label: 'Azure AI Foundry', base_url: null, fields: [{ key: 'base_url', label: 'Endpoint' }],
  secret: 'api_key', secret_label: 'API Key', models: [], backends: ['codex'],
  entra: { fields: [{ key: 'tenant_id', label: 'Directory (tenant) ID' }, { key: 'client_id', label: 'Application (client) ID' }],
    secret: 'client_secret', secret_label: 'Client secret' } };
const custom: CatalogEntry = { id: 'custom', label: 'Custom', base_url: null, secret: 'api_key', secret_label: 'API key',
  fields: [{ key: 'api_format', label: 'API format' }, { key: 'base_url', label: 'Base URL' }], models: [], backends: ['pi', 'claude'] };
const doc: Doc = { integrations: [], model_map: {}, providers: ['openai', 'bedrock', 'qoder', 'azure-foundry', 'custom'], catalog: [openai, bedrock, qoder, azure, custom] };
const entraConn: Integration = { name: 'az', provider: 'azure-foundry', models: [],
  config: { auth: 'entra', base_url: 'https://az.example', tenant_id: 't-1', client_id: 'c-1', client_secret: '__secret__' } };

async function show(meta: CatalogEntry, name: string, onSubmit: jest.Mock, busy = false, editing?: Integration) {
  el = document.createElement('div');
  document.body.appendChild(el);
  const r = createRoot(el);
  root = r;
  await act(async () => { r.render(<KeyForm meta={meta} name={name} doc={doc} editing={editing} busy={busy} onCancel={jest.fn()} onSubmit={onSubmit} />); });
}
const unmount = () => { if (root) { const r = root; act(() => r.unmount()); el.remove(); root = null; } };
const frame = () => act(async () => { await new Promise((r) => requestAnimationFrame(() => r(null))); });
const notice = () => document.querySelector('[role="alertdialog"]') as HTMLElement | null;
const button = (scope: ParentNode, label: string) => [...scope.querySelectorAll('button')].find((b) => b.textContent === label) as HTMLButtonElement;
const keyField = () => el.querySelector('input[type="password"]') as HTMLInputElement;
const REFUSAL = "integration 'default': your OpenAI key didn't work when we tried it: invalid_api_key: Incorrect API key provided. "
  + 'Check that the key is complete and still active with OpenAI, and that your OpenAI account has credit, then save it again.';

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

test('every provider\'s key says it is tried, AWS Bedrock and Qoder too', async () => {
  await show(bedrock, 'AWS Bedrock', jest.fn(), true);
  expect(primary().textContent).toBe('Testing key…');
  expect(el.textContent).toContain('Saving tries the key once with a tiny request to AWS Bedrock, to check that it works and has credit.');
  unmount();
  await show(qoder, 'Qoder', jest.fn(), true);
  expect(primary().textContent).toBe('Testing key…');
  expect(el.textContent).toContain('Saving tries the key once with a tiny request to Qoder, to check that it works and has credit.');
});

test('a Microsoft Entra sign-in and a custom endpoint in Anthropic\'s format just save', async () => {
  await show(azure, 'Azure AI Foundry', jest.fn(), true, entraConn);
  expect(primary().textContent).toBe('Saving');
  expect(el.textContent).not.toContain('Saving tries the key once');
  unmount();
  await show(custom, 'Custom', jest.fn(), true, { name: 'proxy', provider: 'custom', models: [], config: { api_format: 'anthropic', base_url: 'https://llm.example', api_key: '__secret__' } });
  expect(primary().textContent).toBe('Saving');
  expect(el.textContent).not.toContain('Saving tries the key once');
});

test('a key its vendor refused opens a notice with the reason, and Back to the key returns to it, kept and selected', async () => {
  const { toast } = jest.requireMock('../toast') as { toast: jest.Mock };
  toast.mockClear();
  const onSubmit = jest.fn().mockResolvedValue({ ok: false, detail: REFUSAL });
  await show(openai, 'OpenAI', onSubmit);
  const input = keyField();
  type(input, 'sk-not-a-real-key-000000');
  await act(async () => { primary().click(); });
  expect(onSubmit).toHaveBeenCalledTimes(1);
  const dlg = notice() as HTMLElement;
  expect(dlg).not.toBeNull();
  expect(dlg.getAttribute('aria-modal')).toBe('true');
  expect(document.getElementById(dlg.getAttribute('aria-labelledby') || '')?.textContent).toBe('Your OpenAI key wasn\u2019t saved');
  expect(document.getElementById(dlg.getAttribute('aria-describedby') || '')?.textContent).toBe(REFUSAL.replace("integration 'default': y", 'Y'));
  expect(dlg.textContent).not.toContain('sk-not-a-real-key');
  expect(el.querySelector('.keywarn')).toBeNull();                              // no line under the form any more
  expect(toast).not.toHaveBeenCalled();
  await frame();
  expect(document.activeElement).toBe(button(dlg, 'Back to the key'));          // the one action has the focus
  await act(async () => { button(dlg, 'Back to the key').click(); });
  await frame();
  expect(notice()).toBeNull();
  expect(document.activeElement).toBe(input);
  expect(input.value).toBe('sk-not-a-real-key-000000');                         // kept, to fix or replace
  expect([input.selectionStart, input.selectionEnd]).toEqual([0, input.value.length]);
});

test('closing the notice with its close button also goes back to the key, selected', async () => {
  await show(openai, 'OpenAI', jest.fn().mockResolvedValue({ ok: false, detail: REFUSAL }));
  const input = keyField();
  type(input, 'sk-not-a-real-key-000000');
  await act(async () => { primary().click(); });
  const dlg = notice() as HTMLElement;
  await act(async () => { (dlg.querySelector('.sheet-top button[aria-label="Close"]') as HTMLButtonElement).click(); });
  await frame();
  expect(notice()).toBeNull();
  expect(document.activeElement).toBe(input);
  expect([input.selectionStart, input.selectionEnd]).toEqual([0, input.value.length]);
});

test('a Microsoft Entra sign-in that was refused says the connection was not saved, and goes back to the connection', async () => {
  const detail = "integration 'az': Microsoft Entra refused this connection's sign-in: AADSTS7000215: Invalid client secret provided.";
  await show(azure, 'Azure AI Foundry', jest.fn().mockResolvedValue({ ok: false, detail }), false, entraConn);
  await act(async () => { primary().click(); });
  const dlg = notice() as HTMLElement;
  expect(document.getElementById(dlg.getAttribute('aria-labelledby') || '')?.textContent).toBe('Your Azure AI Foundry connection wasn\u2019t saved');
  expect(dlg.textContent).toContain('Microsoft Entra refused this connection\'s sign-in: AADSTS7000215');
  await act(async () => { button(dlg, 'Back to the connection').click(); });
  await frame();
  expect(notice()).toBeNull();
  expect(document.activeElement).toBe(keyField());
});

test('a custom endpoint that was refused says the endpoint was not saved, and goes back to it', async () => {
  const detail = "integration 'proxy': your proxy key didn't work when we tried it: 401: unauthorized. Check that the key is complete and still active with proxy, and that your proxy account has credit, then save it again.";
  await show(custom, 'Custom', jest.fn().mockResolvedValue({ ok: false, detail }), false,
    { name: 'proxy', provider: 'custom', models: [{ canonical: 'm', provider_id: 'm' }], config: { api_format: 'openai', base_url: 'https://llm.example', api_key: '__secret__' } });
  await act(async () => { primary().click(); });
  const dlg = notice() as HTMLElement;
  expect(document.getElementById(dlg.getAttribute('aria-labelledby') || '')?.textContent).toBe('Your endpoint wasn\u2019t saved');
  await act(async () => { button(dlg, 'Back to the endpoint').click(); });
  await frame();
  expect(document.activeElement).toBe(keyField());
});

test('a refusal with no reason is said as before, as a toast', async () => {
  const { toast } = jest.requireMock('../toast') as { toast: jest.Mock };
  toast.mockClear();
  await show(openai, 'OpenAI', jest.fn().mockResolvedValue({ ok: false, detail: '' }));
  type(keyField(), 'sk-not-a-real-key-000000');
  await act(async () => { primary().click(); });
  expect(toast).toHaveBeenCalledWith('Your OpenAI connection could not be saved. Check it and try again.');
  expect(notice()).toBeNull();
});
