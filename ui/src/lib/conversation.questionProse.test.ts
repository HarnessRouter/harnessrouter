// A turn that ends on a question carries the question twice: as text in its last message (for a client that shows only
// text) and as the input_request the card draws. The thread shows the card, so it leaves the text copy out, and only
// that copy: the agent's own words before it stay.
import { msgsFromTurns, questionProse, questionProseRemoved, questionsShown, type AsstMsg, type Block, type InputRequest } from './conversation';

const form: InputRequest = {
  id: 'ir_1', kind: 'form', prompt: 'A few details', title: 'A few details so I can plan your trip',
  questions: [
    { id: 'where', kind: 'free_text', prompt: 'Where would you like to go?' },
    { id: 'who', kind: 'choice', prompt: 'Who is coming along?', options: [{ id: 'just-me', label: 'Just me' }, { id: 'friends', label: 'Friends' }] },
    { id: 'ok', kind: 'confirm', prompt: 'Book refundable fares only?', description: 'They cost a little more.' },
  ],
};
// what the gateway writes (gateway/app.py _input_request_text) for the form above
const gatewayText = [
  'A few details so I can plan your trip',
  '1. Where would you like to go?',
  '2. Who is coming along?', '- Just me (just-me)', '- Friends (friends)',
  '3. Book refundable fares only?', 'They cost a little more.', '- Yes (yes)', '- No (no)',
].join('\n');

test('the text copy is written the way the gateway writes it', () => {
  expect(questionProse(form)).toBe(gatewayText);
  expect(questionProse({ id: 'ir_2', kind: 'choice', prompt: 'Red or blue?', options: [{ id: 'red', label: 'Red' }, { id: 'blue', label: 'Blue' }] }))
    .toBe('Red or blue?\n- Red (red)\n- Blue (blue)');
  expect(questionProse({ id: 'ir_3', kind: 'free_text', prompt: 'Your name?', title: 'One thing first' })).toBe('One thing first\nYour name?');
});

test('the copy goes and the agent\'s own words stay', () => {
  const blocks: Block[] = [
    { kind: 'tools', reasoning: '', steps: [] },
    { kind: 'text', text: 'I will ask a few things first.\n\n' + gatewayText + '\n' },
  ];
  expect(questionProseRemoved(blocks, form)).toEqual([blocks[0], { kind: 'text', text: 'I will ask a few things first.' }]);
});

test('a block that held only the copy goes', () => {
  const blocks: Block[] = [{ kind: 'tools', reasoning: '', steps: [] }, { kind: 'text', text: gatewayText }];
  expect(questionProseRemoved(blocks, form)).toEqual([blocks[0]]);
});

test('text that is not an exact copy, an error, or a turn with no question is left as it is', () => {
  const near: Block[] = [{ kind: 'text', text: gatewayText.replace('Friends', 'Family') }];
  expect(questionProseRemoved(near, form)).toBe(near);
  const err: Block[] = [{ kind: 'text', text: gatewayText, error: true }];
  expect(questionProseRemoved(err, form)).toBe(err);
  const plain: Block[] = [{ kind: 'text', text: gatewayText }];
  expect(questionProseRemoved(plain, undefined)).toBe(plain);
});

test('a reopened task has the question as its record has it: whether the thread shows it is the view\'s to say', () => {
  const read = questionProse(form, false);
  const turn = { id: 'r1', status: 'incomplete', user: 'Plan it', assistant: 'First, a few things.\n\n' + read, tools: [], files: [], input_request: form };
  const { msgs } = msgsFromTurns([turn] as unknown as Parameters<typeof msgsFromTurns>[0]);
  expect(msgs[1]).toMatchObject({ role: 'assistant', blocks: [{ kind: 'text', text: 'First, a few things.\n\n' + read }] });
  expect(questionsShown(msgs, 'ir_1')[1]).toMatchObject({ blocks: [{ kind: 'text', text: 'First, a few things.' }] });
});

test('after a reload, a question written without ids shows as it came', () => {
  const m: AsstMsg = { role: 'assistant', status: 'incomplete', incompleteReason: 'input_required', files: [],
    blocks: [{ kind: 'text', text: 'First.\n\n' + questionProse(form, false) }] };
  expect(questionsShown([m])[0]).toBe(m);
  // and one still open, on a task that is read only here: once, in the same words
  expect((questionsShown([{ ...m, inputRequest: form }])[0] as AsstMsg).blocks).toEqual(m.blocks);
});

describe('the question in the thread', () => {
  const asked = (text: string): AsstMsg => ({ role: 'assistant', status: 'incomplete', incompleteReason: 'input_required', files: [],
    blocks: [{ kind: 'text', text }], inputRequest: form });
  const words = gatewayText.replace(/ \((just-me|friends|yes|no)\)/g, '');

  test('on the card, it leaves the thread', () => {
    expect((questionsShown([asked('First, a few things.\n\n' + gatewayText)], 'ir_1')[0] as AsstMsg).blocks)
      .toEqual([{ kind: 'text', text: 'First, a few things.' }]);
  });
  test('answered since, expired or read only, it stays in words, without the choices\' ids', () => {
    expect(words).not.toContain('(');
    expect((questionsShown([asked('First, a few things.\n\n' + gatewayText)])[0] as AsstMsg).blocks)
      .toEqual([{ kind: 'text', text: 'First, a few things.\n\n' + words }]);
    expect((questionsShown([asked(gatewayText)], 'ir_other')[0] as AsstMsg).blocks).toEqual([{ kind: 'text', text: words }]);
  });
  test('a message with no question is the same one', () => {
    const m: AsstMsg = { role: 'assistant', status: 'done', files: [], blocks: [{ kind: 'text', text: 'Done.' }] };
    expect(questionsShown([m])[0]).toBe(m);
  });
});
