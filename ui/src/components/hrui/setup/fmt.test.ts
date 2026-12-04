import { doneLabel, MEASURED_MS } from './fmt';

test('a finished turn says how long it took only when that time was measured', () => {
  expect(doneLabel(6000)).toBe('Done in 6.0 s');
  expect(doneLabel(320)).toBe('Done in 320 ms');
  expect(doneLabel(MEASURED_MS)).toBe('Done in 50 ms');
  // a start and an end that arrived together (a call's events replayed in one tick) measured nothing
  expect(doneLabel(0)).toBe('Done');
  expect(doneLabel(MEASURED_MS - 1)).toBe('Done');
  expect(doneLabel(-5)).toBe('Done');
  expect(doneLabel(null)).toBe('Done');
  expect(doneLabel(undefined)).toBe('Done');
  expect(doneLabel(Number.NaN)).toBe('Done');
});

test('a turn read back from its record with no figure of its own says the whole seconds the record kept', () => {
  expect(doneLabel(null, 3)).toBe('Done in 3 s');
  expect(doneLabel(0, 3)).toBe('Done in 3 s');
  expect(doneLabel(null, 0)).toBe('Done');
  // a measured time comes first
  expect(doneLabel(1200, 3)).toBe('Done in 1.2 s');
});
