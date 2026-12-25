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

test('a name that only begins a made file is not a link', () => {
  expect(replyFilePath('index.ts', ['index.tsx'])).toBe('');
  expect(replyFilePath('/workspace/report', ['report.pdf'])).toBe('');
});

test('a folder that holds a made file is a link, with or without its trailing slash', () => {
  expect(replyFilePath('/workspace/reports', made)).toBe('reports');
  expect(replyFilePath('/workspace/reports/', made)).toBe('reports/');
});

test('a ./ in the link resolves to the exact file the task made', () => {
  const two = ['lib/index.ts', 'src/index.ts'];
  expect(replyFilePath('./src/index.ts', two)).toBe('src/index.ts');
  expect(replyFilePath('/workspace/./src/index.ts', two)).toBe('src/index.ts');
  expect(replyFilePath('./reports/Makefile', made)).toBe('reports/Makefile');
});
