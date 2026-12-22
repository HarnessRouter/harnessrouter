/** The model a turn ran on, by the one name the console has for it: the turn's own `model`. `served_model` is the
 *  provider's name for that same model, dated or with its vendor ("gpt-5.5-2026-04-24", "openai/gpt-6.1-sol"). It is
 *  no choice in the menu, and a follow-up that sends it is refused, so it is read only for a record that names no
 *  model, and then without its vendor and its date. */
export function turnModelOf(t: unknown): string {
  const x = t as { _model?: string; model?: string | null; served_model?: string | null };
  const served = (x.served_model || '').split(',').pop()!.trim().split('/').pop() || '';
  return String(x._model || x.model || served.replace(/-(\d{4}-\d{2}-\d{2}|20\d{6})$/, '') || '');
}
