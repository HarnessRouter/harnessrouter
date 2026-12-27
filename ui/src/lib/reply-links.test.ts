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

test("a link names only a file inside the task's folder", () => {
  for (const known of [[], ['reports/Makefile', 'x.txt']])
    for (const x of ['/workspace/../../settings', 'sandbox:/workspace/../x.txt', '/workspace/%2e%2e/x.txt', '/workspace/reports/../../x.txt',
      '../x.txt', '/workspace/..', '/workspace/a/%2E%2E%2Fx.txt', '/workspace/.', '/workspace/./../x.txt'])
      expect(replyFilePath(x, known)).toBe('');
  for (const x of ['..', './..', '%2e%2e']) expect(replyFilePath(x, ['..'])).toBe('');   // whatever the list holds
  expect(replyFilePath('/workspace/a..b/x.txt')).toBe('a..b/x.txt');
  expect(replyFilePath('/workspace/.env.example')).toBe('.env.example');
});
