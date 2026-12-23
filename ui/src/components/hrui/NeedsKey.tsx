'use client';
// The voice models an instance could call on, had it a key for them: each a row that leads to where the key is added. Any
// other model without a key is left out of a list; a voice model runs on so few kinds of key that its absence says nothing.
import { modelsNeeding } from '@/lib/harness';
import { providerName } from '@/lib/providers';

const an = (name: string) => (/^[aeiou]/i.test(name) ? 'an' : 'a');

/** "Add an Azure OpenAI key" */
export const addKey = (provider: string) => `Add ${an(providerName(provider))} ${providerName(provider)} key`;

/** The kind of key `model` needs and this instance does not have, as a sentence that leads there; null when none is needed. */
export function needsKeyLine(backend: string | null | undefined, model: string) {
  const x = modelsNeeding(backend).find((m) => m.id === model);
  return x ? <><a className="link-q inl" href="/byok">{addKey(x.provider)}</a> to use {x.id}.</> : null;
}

export function NeedsKeyRows({ backend, q = '' }: { backend: string | null | undefined; q?: string }) {
  const rows = modelsNeeding(backend).filter((x) => x.id.toLowerCase().includes(q.trim().toLowerCase()));
  return <>{rows.map((x) => (
    <a key={x.id} className="nw-opt dd-o two" href="/byok" data-testid="needs-key">
      <span className="chk" /><b className="mono">{x.id}</b><small className="link-q">{addKey(x.provider)}</small>
    </a>
  ))}</>;
}
