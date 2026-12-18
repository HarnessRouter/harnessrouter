import { replyFilePath } from './reply-links';

const made = ['reports/Makefile'];

test('resolves a produced extensionless relative path', () => {
  expect(replyFilePath('reports/Makefile', made)).toBe('reports/Makefile');
  expect(replyFilePath('/workspace/reports/Makefile', made)).toBe('reports/Makefile');
  expect(replyFilePath('reports/unknown', made)).toBeNull();
});

test('preserves web URLs containing workspace paths', () => {
  expect(replyFilePath('https://example.org/workspace/reports/Makefile', made)).toBeNull();
});
