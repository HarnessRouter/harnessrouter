// Speaking into Start's box: how what is heard joins what was written, and what a stop says.
import { joined, whyStopped } from './dictate';

describe('joined', () => {
  test('what is heard follows what the box held, one space between', () => {
    expect(joined('Answer support emails', ' in our tone ')).toBe('Answer support emails in our tone');
    expect(joined('Answer support emails ', 'in our tone')).toBe('Answer support emails in our tone');
  });
  test('an empty box takes what is heard as it is', () => { expect(joined('', ' review a contract')).toBe('review a contract'); });
  test('nothing heard changes nothing', () => { expect(joined('Draft a reply', '  ')).toBe('Draft a reply'); });
});

describe('whyStopped', () => {
  test('a plain stop, silence, or a stop of our own says nothing', () => {
    for (const e of ['', 'aborted', 'no-speech']) expect(whyStopped(e)).toBe('');
  });
  test('a refused microphone says where to allow it', () => {
    for (const e of ['not-allowed', 'service-not-allowed']) expect(whyStopped(e)).toContain('Allow it in your browser');
  });
  test('no microphone, the network and anything else each say so', () => {
    expect(whyStopped('audio-capture')).toBe('No microphone was found.');
    expect(whyStopped('network')).toContain('Try again');
    expect(whyStopped('language-not-supported')).toContain('Try again');
  });
});

describe('DICTATION_NOTE', () => {
  it('says the browser turns the voice into text and names the speech service it goes through (CAT 12-06)', async () => {
    const { DICTATION_NOTE } = await import('./dictate');
    expect(DICTATION_NOTE).toMatch(/browser/i);
    expect(DICTATION_NOTE).toMatch(/speech service/i);
  });
});
