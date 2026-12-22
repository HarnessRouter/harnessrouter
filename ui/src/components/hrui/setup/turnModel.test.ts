import { turnModelOf } from './turnModel';

// A task opened again takes its model from its last turn, and the next message is sent on that name. With the provider's
// dated name there ("gpt-5.5-2026-04-24"), the menu showed a model nobody offers and the message was refused.
describe('the model of a turn read back from its record', () => {
  it("is the model the turn was asked on, never the provider's dated name for it", () => {
    expect(turnModelOf({ model: 'gpt-5.5', served_model: 'gpt-5.5-2026-04-24' })).toBe('gpt-5.5');
    expect(turnModelOf({ model: 'claude-haiku-5.5', served_model: 'anthropic/claude-haiku-5-5-20261001' })).toBe('claude-haiku-5.5');
  });
  it('is the served name without its vendor and its date when the record names no model', () => {
    expect(turnModelOf({ model: null, served_model: 'openai/gpt-6.1-sol' })).toBe('gpt-6.1-sol');
    expect(turnModelOf({ served_model: 'openai/gpt-5.5-2026-04-24' })).toBe('gpt-5.5');
    expect(turnModelOf({ served_model: 'deepseek/deepseek-v4.1-flash-1214' })).toBe('deepseek-v4.1-flash-1214');
  });
  it('is empty when the record names neither', () => { expect(turnModelOf({})).toBe(''); expect(turnModelOf({ served_model: null })).toBe(''); });
});
