/** @jest-environment jsdom */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';
import { inputRequestOf, type InputRequest } from '@/lib/conversation';
import { incompleteWhy, viewTurn } from './AgentTurns';
import { InputRequestCard, rangeOf, refusedQuestion, requestExpired, shownOf } from './InputRequestCard';

const ask = (over: Partial<InputRequest>): InputRequest => ({ id: 'inreq_1', kind: 'free_text', prompt: 'Which one?', ...over });

// the 4-question form of the design review: a single choice with descriptions and Something else, a multiple
// choice with Something else, words with a placeholder, and a number from 1 to 10
const FORM: InputRequest = {
  id: 'inreq_f', kind: 'form', prompt: 'A few questions', title: 'A quick tour of every question type',
  questions: [
    { id: 'q1', kind: 'choice', header: 'Plan', prompt: 'Which plan?', allow_other: true,
      options: [{ id: 'starter', label: 'Starter', description: 'For one person' }, { id: 'team', label: 'Team', description: 'Up to 20 people' }] },
    { id: 'q2', kind: 'choice', header: 'Sources', prompt: 'Which sources?', multiple: true, allow_other: true,
      options: [{ id: 'email', label: 'Email' }, { id: 'calendar', label: 'Calendar' }, { id: 'slack', label: 'Slack' }] },
    { id: 'q3', kind: 'free_text', header: 'First use', prompt: 'What first?', placeholder: 'e.g. summarizing long email threads every Monday' },
    { id: 'q4', kind: 'number', header: 'Team size', prompt: 'How many people?', min: 1, max: 10, step: 1 },
  ],
};

const btn = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const prompt = () => document.querySelector('.ir-q')?.textContent;

describe('the question a task ended on', () => {
  it('takes one option id for a single choice, at a click, and shows its label as the message', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({ kind: 'choice', options: [{ id: 'l', label: 'Left' }, { id: 'r', label: 'Right' }] })} onAnswer={on} />);
    expect(screen.getByRole('radiogroup', { name: 'Which one?' })).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: /Right/ }));
    expect(on).toHaveBeenCalledWith({ answer: 'r' }, 'Right', expect.anything());
  });

  it('answers a confirm with no options yes or no, with no Something else', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({ kind: 'confirm', allow_other: true })} onAnswer={on} />);
    expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['Yes', 'No']);
    fireEvent.click(screen.getByRole('radio', { name: /No/ }));
    expect(on).toHaveBeenCalledWith({ answer: 'no' }, 'No', expect.anything());
  });

  it('never shows a secret: a password field, and a thread message that does not hold it', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({ kind: 'secret', prompt: 'The token?' })} onAnswer={on} />);
    const box = screen.getByLabelText('The token?') as HTMLInputElement;
    expect(box.type).toBe('password');
    expect(box.autocomplete).toBe('off');
    fireEvent.change(box, { target: { value: 's3cret-value' } });
    fireEvent.click(btn('Submit'));
    expect(on).toHaveBeenCalledWith({ answer: 's3cret-value' }, 'Answer sent privately', expect.anything());
    expect(box.value).toBe('');
  });

  it('sends nothing empty, and shows words as written; Enter sends, Shift+Enter does not', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({ placeholder: 'e.g. blue' })} onAnswer={on} />);
    const box = screen.getByLabelText('Which one?') as HTMLTextAreaElement;
    expect(box.tagName).toBe('TEXTAREA');
    expect(box.placeholder).toBe('e.g. blue');
    expect(btn('Submit').disabled).toBe(true);
    fireEvent.change(box, { target: { value: ' blue ' } });
    expect(btn('Submit').disabled).toBe(false);
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
    expect(on).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(on).toHaveBeenCalledWith({ answer: 'blue' }, 'blue', expect.anything());
  });

  it('skips a single question as null', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({})} onAnswer={on} />);
    fireEvent.click(btn('Skip'));
    expect(on).toHaveBeenCalledWith({ answer: null }, 'Skipped', expect.anything());
  });

  it('comes back with what was entered and why it did not go, and sends the same again', () => {
    const on = jest.fn();
    const first = render(<InputRequestCard request={FORM} onAnswer={on} />);
    fireEvent.click(screen.getByRole('radio', { name: /Team/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Slack' }));
    fireEvent.click(btn('Next'));
    fireEvent.click(btn('Skip'));
    fireEvent.change(screen.getByLabelText('How many people?'), { target: { value: '7' } });
    fireEvent.click(btn('Submit'));
    const [reply, shown, entered] = on.mock.calls[0];
    first.unmount();
    render(<InputRequestCard request={FORM} onAnswer={on} entered={entered} refused={{ message: 'Not sent. Check your connection and try again.' }} />);
    expect(screen.getByRole('alert').textContent).toBe('Not sent. Check your connection and try again.');
    expect((screen.getByLabelText('How many people?') as HTMLInputElement).value).toBe('7');
    expect(screen.getByLabelText('How many people?').getAttribute('aria-invalid')).toBeNull();   // nothing wrong with the number itself
    fireEvent.click(btn('Submit'));
    expect(on.mock.calls[1].slice(0, 2)).toEqual([reply, shown]);
    expect(reply).toEqual({ answers: { q1: 'team', q2: ['slack'], q3: null, q4: 7 } });
  });

  it('never hands a secret back for a card that returns', () => {
    const on = jest.fn();
    render(<InputRequestCard request={ask({ kind: 'secret', prompt: 'The token?' })} onAnswer={on} />);
    fireEvent.change(screen.getByLabelText('The token?'), { target: { value: 's3cret-value' } });
    fireEvent.click(btn('Submit'));
    expect(JSON.stringify(on.mock.calls[0][2])).not.toContain('s3cret-value');
  });

  it('says so in plain words when an answer came too late, and offers nothing to send', () => {
    render(<InputRequestCard request={ask({ closed: 'gone' })} onAnswer={jest.fn()} />);
    expect(screen.getByRole('status').textContent).toBe('This question is no longer open. Write a message to go on.');
    expect(screen.queryByRole('button')).toBeNull();
    expect(requestExpired(ask({ closed: 'expired' }))).toBe(true);
  });

  it('says so when it has expired, and offers nothing to send', () => {
    expect(requestExpired(ask({ expires_at: 100 }), 100)).toBe(true);
    expect(requestExpired(ask({ expires_at: 101 }), 100)).toBe(false);
    expect(requestExpired(ask({}), 100)).toBe(false);
    render(<InputRequestCard request={ask({ expires_at: 1 })} onAnswer={jest.fn()} />);
    expect(screen.getByRole('status').textContent).toContain('expired');
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('does not read as a failure: a turn that asked is finished, and one a limit stopped is not', () => {
    const msg = (incompleteReason: string) => ({ role: 'assistant', blocks: [], files: [], status: 'incomplete', incompleteReason }) as never;
    expect(viewTurn(msg('input_required'), null).status).toBe('done');
    expect(viewTurn(msg('max_steps'), null).status).not.toBe('done');
  });

  it('says it is asking, above the card, with the title and the question', () => {
    render(<InputRequestCard request={ask({ title: 'Before I start', description: 'One word is enough.' })} onAnswer={jest.fn()} />);
    expect(screen.getByRole('status').textContent).toBe('Asking a question');
    expect(document.querySelector('.ir-title')?.textContent).toBe('Before I start');
    expect(prompt()).toBe('Which one?');
    expect(document.querySelector('.ir-desc')?.textContent).toBe('One word is enough.');
  });

  it('reads the question from the end of a response, and an incomplete turn says why', () => {
    expect(inputRequestOf({ output: [{ type: 'message' }, { type: 'input_request', id: 'inreq_9', kind: 'confirm', prompt: 'p' }] })?.id).toBe('inreq_9');
    expect(inputRequestOf({ output: [{ type: 'message' }] })).toBeUndefined();
    expect(inputRequestOf(undefined)).toBeUndefined();
    expect(incompleteWhy('input_required')).toBe('Waiting for your answer.');
    expect(incompleteWhy('max_output_tokens')).toBe('The model reached its output limit, so the answer is cut short. Ask it to go on.');
  });
});

describe('a form', () => {
  it('without a title does not say its questions twice, and keeps words of its own', () => {
    const questions = [{ id: 'q1', kind: 'free_text', prompt: 'Why is it summer?' }, { id: 'q2', kind: 'free_text', prompt: 'And winter?' }];
    const form = (prompt: string) => ({ ...FORM, title: undefined, prompt, questions }) as typeof FORM;
    const { rerender } = render(<InputRequestCard request={form('Why is it summer?; And winter?')} onAnswer={jest.fn()} />);
    expect(document.querySelector('.ir-title')).toBeNull();
    expect(prompt()).toBe('Why is it summer?');
    rerender(<InputRequestCard request={form('Two short ones')} onAnswer={jest.fn()} />);
    expect(document.querySelector('.ir-title')?.textContent).toBe('Two short ones');
  });

  it('moves on at a single choice, and sends every answer once, after the last, skipped ones as null', () => {
    const on = jest.fn();
    render(<InputRequestCard request={FORM} onAnswer={on} />);
    expect(document.querySelector('.ir-title')?.textContent).toBe('A quick tour of every question type');
    expect(screen.getByText('1 of 4')).toBeTruthy();
    expect(btn('Next').disabled).toBe(true);
    fireEvent.click(screen.getByRole('radio', { name: /Team/ }));
    // a single choice moves on by itself, and nothing is sent yet
    expect(prompt()).toBe('Which sources?');
    expect(screen.getByText('2 of 4')).toBeTruthy();
    expect(on).not.toHaveBeenCalled();
    fireEvent.click(btn('Skip'));
    expect(prompt()).toBe('What first?');
    fireEvent.change(screen.getByLabelText('What first?'), { target: { value: 'Monday threads' } });
    fireEvent.click(btn('Next'));
    expect(prompt()).toBe('How many people?');
    fireEvent.click(btn('Skip'));
    expect(on).toHaveBeenCalledTimes(1);
    const [reply, shown] = on.mock.calls[0];
    expect(reply).toEqual({ answers: { q1: 'team', q2: null, q3: 'Monday threads', q4: null } });
    expect(shown).toBe('Plan: Team\nSources: Skipped\nFirst use: Monday threads\nTeam size: Skipped');
  });

  it('a multiple choice counts what is checked, and Next waits for one', () => {
    const on = jest.fn();
    render(<InputRequestCard request={FORM} onAnswer={on} />);
    fireEvent.click(btn('Next question'));
    expect(prompt()).toBe('Which sources?');
    expect(screen.getByRole('group', { name: 'Which sources?' })).toBeTruthy();
    expect(screen.getByText('0 selected')).toBeTruthy();
    expect(btn('Next').disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Email' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Slack' }));
    expect(screen.getByRole('checkbox', { name: 'Email' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByText('2 selected')).toBeTruthy();
    expect(btn('Next').disabled).toBe(false);
    // Something else: a box of its own words, checked once it has some
    fireEvent.click(screen.getByRole('checkbox', { name: 'Something else' }));
    const own = screen.getByLabelText('Something else: your own answer') as HTMLInputElement;
    expect(own.placeholder).toBe('Type your own answer');
    expect(screen.getByText('2 selected')).toBeTruthy();
    fireEvent.change(own, { target: { value: 'Linear' } });
    expect(screen.getByText('3 selected')).toBeTruthy();
    // unchecking one of the options takes it out
    fireEvent.click(screen.getByRole('checkbox', { name: 'Slack' }));
    expect(screen.getByText('2 selected')).toBeTruthy();
    fireEvent.click(btn('Next'));
    expect(prompt()).toBe('What first?');
    fireEvent.click(btn('Skip'));
    fireEvent.click(btn('Skip'));
    expect(on.mock.calls[0][0]).toEqual({ answers: { q1: null, q2: ['email', 'Linear'], q3: null, q4: null } });
    expect(on.mock.calls[0][1]).toContain('Sources: Email, Linear');
  });

  it('a single choice takes the person’s own words in Something else', () => {
    const on = jest.fn();
    render(<InputRequestCard request={{ ...FORM, questions: [FORM.questions![0]] , kind: 'form' }} onAnswer={on} />);
    const other = screen.getByRole('radio', { name: /Something else/ });
    fireEvent.click(other);
    const own = screen.getByLabelText('Something else: your own answer') as HTMLInputElement;
    expect(document.activeElement).toBe(own);
    expect(btn('Submit').disabled).toBe(true);
    fireEvent.change(own, { target: { value: 'The free one' } });
    expect(btn('Submit').disabled).toBe(false);
    fireEvent.submit(own.closest('form')!);
    expect(on).toHaveBeenCalledWith({ answers: { q1: 'The free one' } }, 'Plan: The free one', expect.anything());
  });

  it('the pager moves between questions and keeps each answer', () => {
    render(<InputRequestCard request={FORM} onAnswer={jest.fn()} />);
    expect(btn('Previous question').disabled).toBe(true);
    fireEvent.click(screen.getByRole('radio', { name: /Starter/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Calendar' }));
    fireEvent.click(btn('Previous question'));
    expect(prompt()).toBe('Which plan?');
    expect(screen.getByRole('radio', { name: /Starter/ }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(btn('Next question'));
    expect(screen.getByRole('checkbox', { name: 'Calendar' }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(btn('Next question'));
    fireEvent.click(btn('Next question'));
    expect(screen.getByText('4 of 4')).toBeTruthy();
    expect(btn('Next question').disabled).toBe(true);
  });

  it('a number shows its range, waits for one inside it, and steps with the arrow keys', () => {
    const on = jest.fn();
    render(<InputRequestCard request={{ ...FORM, questions: [FORM.questions![3]] }} onAnswer={on} />);
    const box = screen.getByLabelText('How many people?') as HTMLInputElement;
    expect(box.getAttribute('inputmode')).toBe('numeric');
    expect(screen.getByText('1–10')).toBeTruthy();
    fireEvent.change(box, { target: { value: '12' } });
    expect(btn('Submit').disabled).toBe(true);
    expect(box.getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByText('Enter a number from 1 to 10.')).toBeTruthy();
    fireEvent.change(box, { target: { value: 'seven' } });
    expect(btn('Submit').disabled).toBe(true);
    fireEvent.change(box, { target: { value: '7' } });
    expect(btn('Submit').disabled).toBe(false);
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    expect(box.value).toBe('8');
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    expect(box.value).toBe('10');                 // never past the top
    fireEvent.keyDown(box, { key: 'ArrowDown' });
    fireEvent.click(btn('Submit'));
    expect(on).toHaveBeenCalledWith({ answers: { q4: 9 } }, 'Team size: 9', expect.anything());
  });

  it('a secret in a form is sent, and its line says only that it was sent privately', () => {
    const on = jest.fn();
    const req: InputRequest = { id: 'inreq_s', kind: 'form', prompt: 'Access', questions: [
      { id: 'q1', kind: 'secret', prompt: 'Your token?' },
      { id: 'q2', kind: 'confirm', header: 'Go', prompt: 'Start now?' },
    ] };
    render(<InputRequestCard request={req} onAnswer={on} />);
    fireEvent.change(screen.getByLabelText('Your token?'), { target: { value: 'tok-123' } });
    fireEvent.click(btn('Next'));
    fireEvent.click(screen.getByRole('radio', { name: /Yes/ }));
    expect(on).toHaveBeenCalledWith({ answers: { q1: 'tok-123', q2: 'yes' } }, 'Your token?: sent privately\nGo: Yes', expect.anything());
    expect(on.mock.calls[0][1]).not.toContain('tok-123');
  });

  it.each([
    ['alone', ask({ kind: 'confirm', prompt: 'Delete it?' })],
    ['in a form', ask({ kind: 'form', prompt: 'Two', questions: [{ id: 'q1', kind: 'confirm', prompt: 'Delete it?' }, { id: 'q2', kind: 'free_text', prompt: 'Why?' }] })],
  ])('no letter answers a yes or no (%s), and no row shows one', (_n, request) => {
    const on = jest.fn();
    render(<InputRequestCard request={request} onAnswer={on} />);
    const card = document.querySelector('form') as HTMLElement;
    const rows = screen.getAllByRole('radio');
    for (const el of [card, ...rows]) for (const key of ['a', 'b', 'y', 'n', 'A', 'B', 'Y', 'N']) fireEvent.keyDown(el, { key });
    expect(on).not.toHaveBeenCalled();
    expect(prompt()).toBe('Delete it?');
    expect(screen.getAllByRole('radio').map((r) => r.getAttribute('aria-checked'))).toEqual(['false', 'false']);
    expect(document.querySelectorAll('.ir-key')).toHaveLength(0);
    // the rows are buttons, so Enter and Space on the one in focus press it as a click does
    expect(rows.map((r) => r.tagName)).toEqual(['BUTTON', 'BUTTON']);
    fireEvent.click(rows[1]);
    if (request.kind === 'form') expect(prompt()).toBe('Why?');
    else expect(on).toHaveBeenCalledWith({ answer: 'no' }, 'No', expect.anything());
  });

  it('answers from the keyboard: a letter picks, the arrows move between rows', () => {
    const on = jest.fn();
    render(<InputRequestCard request={FORM} onAnswer={on} />);
    const rows = screen.getAllByRole('radio');
    rows[0].focus();
    fireEvent.keyDown(rows[0], { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1], { key: 'b' });
    expect(prompt()).toBe('Which sources?');
    // the next question's first row has the focus
    expect(document.activeElement).toBe(screen.getByRole('checkbox', { name: 'Email' }));
    fireEvent.click(btn('Previous question'));
    expect(screen.getByRole('radio', { name: /Team/ }).getAttribute('aria-checked')).toBe('true');
    // only the chosen row is in the Tab order
    expect(screen.getAllByRole('radio').map((r) => r.tabIndex)).toEqual([-1, 0, -1]);
  });
});

describe('what the thread shows', () => {
  it('labels, never option ids; a range in words', () => {
    expect(shownOf(FORM, { answers: { q1: 'starter', q2: ['email', 'calendar'], q3: 'x', q4: 3 } }))
      .toBe('Plan: Starter\nSources: Email, Calendar\nFirst use: x\nTeam size: 3');
    expect(shownOf(FORM, { answers: {} })).toBe('Plan: Skipped\nSources: Skipped\nFirst use: Skipped\nTeam size: Skipped');
    expect(rangeOf({ kind: 'number', prompt: '', min: 1, max: 10 })).toBe('1–10');
    expect(rangeOf({ kind: 'number', prompt: '', min: 2 })).toBe('2 or more');
    expect(rangeOf({ kind: 'number', prompt: '', max: 5 })).toBe('Up to 5');
    expect(rangeOf({ kind: 'number', prompt: '' })).toBe('');
  });
});

// A call hands the card back what became of its answer (call/CallBar.tsx): refused, or taken.
describe('what became of the answer', () => {
  it('a refusal says why under the answer, as an alert, until the answer is changed', () => {
    const { rerender } = render(<InputRequestCard request={ask({ placeholder: 'e.g. blue' })} onAnswer={jest.fn()} />);
    expect(document.querySelector('.ir-refused')).toBeNull();
    rerender(<InputRequestCard request={ask({ placeholder: 'e.g. blue' })} onAnswer={jest.fn()} refused={{ message: 'Say one colour.', param: 'answer' }} />);
    const why = document.querySelector('.ir-refused')!;
    expect([why.textContent, why.getAttribute('role'), why.className]).toEqual(['Say one colour.', 'alert', 'ir-hint bad ir-refused']);
    // the question still stands: its answer can be written again
    fireEvent.change(screen.getByLabelText('Which one?'), { target: { value: 'blue' } });
    expect(document.querySelector('.ir-refused')).toBeNull();
    expect(btn('Submit').disabled).toBe(false);
  });

  it('a refusal with no words still says the answer did not fit', () => {
    render(<InputRequestCard request={ask({ kind: 'choice', options: [{ id: 'l', label: 'Left' }] })} onAnswer={jest.fn()} refused={{ message: ' ' }} />);
    expect(screen.getByRole('alert').textContent).toBe('That answer didn’t fit. Try another.');
  });

  it('a number refused takes the range’s line, as an out-of-range number does', () => {
    render(<InputRequestCard request={{ ...FORM, questions: [FORM.questions![3]] }} onAnswer={jest.fn()} refused={{ message: 'At most 6 tonight.', param: 'answers.q4' }} />);
    const box = screen.getByLabelText('How many people?') as HTMLInputElement;
    expect(box.getAttribute('aria-invalid')).toBe('true');
    const line = document.getElementById(box.getAttribute('aria-describedby')!)!;
    expect([line.textContent, line.className]).toEqual(['At most 6 tonight.', 'ir-hint bad']);
    expect(screen.queryByText('1–10')).toBeNull();
  });

  it('a refusal naming one of a form’s questions brings that question back, its answers kept', () => {
    const { rerender } = render(<InputRequestCard request={FORM} onAnswer={jest.fn()} />);
    fireEvent.click(screen.getByRole('radio', { name: /Team/ }));
    fireEvent.click(btn('Skip'));
    expect(prompt()).toBe('What first?');
    rerender(<InputRequestCard request={FORM} onAnswer={jest.fn()} refused={{ message: 'Pick a plan you can buy.', param: 'input[0].answers.q1' }} />);
    expect(prompt()).toBe('Which plan?');
    expect(screen.getByRole('radio', { name: /Team/ }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByRole('alert').textContent).toBe('Pick a plan you can buy.');
    // its words stay with that question
    fireEvent.click(btn('Next question'));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(refusedQuestion(FORM, 'answers.q3')).toBe('q3');
    expect(refusedQuestion(FORM, 'answers')).toBe('');
    expect(refusedQuestion(ask({}), 'answer')).toBe('');
  });

  it('answered: the chip says so, the question with the answer in words, and nothing to press', () => {
    const { rerender } = render(<InputRequestCard request={FORM} onAnswer={jest.fn()} answered={'Plan: Team\nSources: Skipped'} />);
    expect(screen.getByRole('status').textContent).toBe('Answered');
    expect(document.querySelector('.ir-chip')!.className).toBe('ir-chip ok');
    expect(document.querySelector('.ir-title')?.textContent).toBe('A quick tour of every question type');
    expect(prompt()).toBe('A few questions');
    expect(document.querySelector('.ir-said')?.textContent).toBe('Plan: Team\nSources: Skipped');
    expect(screen.queryByRole('button')).toBeNull();
    // taken without a tap here: it says only that
    rerender(<InputRequestCard request={ask({ title: 'Which one?' })} onAnswer={jest.fn()} answered="" />);
    expect(document.querySelector('.ir-title')).toBeNull();
    expect(document.querySelector('.ir-said')).toBeNull();
  });
});

test('a question taller than its card shows, at the edge, that there is more', () => {
  const css = readFileSync(join(__dirname, 'input-request.css'), 'utf8');
  const body = /#hrui \.ir-body \{([^}]*)\}/.exec(css)?.[1] || '';
  expect(body).toMatch(/overflow-y: auto/);
  for (const edge of ['top', 'bottom']) {   // a cover that travels with the words, over a line that stays
    const cover = body.indexOf(`linear-gradient(var(--bg), var(--bg)) ${edge} / 100% 3px no-repeat local`);
    const line = body.indexOf(`linear-gradient(var(--line), var(--line)) left 0 ${edge} 1px / 100% 1px no-repeat scroll`);
    expect(cover).toBeGreaterThan(-1);
    expect(line).toBeGreaterThan(cover);
  }
});
