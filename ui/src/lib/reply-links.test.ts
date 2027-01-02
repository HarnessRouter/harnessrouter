import { filePathBeside, replyFilePath } from './reply-links';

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

const SID = 'hsess' + 'a'.repeat(32), OTHER = 'hsess' + 'b'.repeat(32);

test("a file of this task by its full place is that file; another task's, or one with no task known, is not", () => {
  const known = ['charts/a.svg'];
  expect(replyFilePath(`/data/workspaces/${SID}/charts/a.svg`, known, SID)).toBe('charts/a.svg');
  expect(replyFilePath(`sandbox:/data/workspaces/${SID}/charts/a.svg`, known, SID)).toBe('charts/a.svg');
  expect(replyFilePath(`/data/workspaces/${SID}/charts/b%20c.svg`, [], SID)).toBe('charts/b c.svg');
  expect(replyFilePath(`/data/workspaces/${OTHER}/charts/a.svg`, known, SID)).toBeNull();
  expect(replyFilePath(`/data/workspaces/${SID}x/charts/a.svg`, known, SID)).toBeNull();
  expect(replyFilePath(`/data/workspaces/${SID}/charts/a.svg`, known)).toBeNull();
  expect(replyFilePath(`https://elsewhere.example/data/workspaces/${SID}/charts/a.svg`, known, SID)).toBeNull();
  for (const up of ['../' + OTHER + '/charts/a.svg', '%2e%2e/' + OTHER + '/charts/a.svg', 'charts/../../a.svg'])
    expect(replyFilePath(`/data/workspaces/${SID}/${up}`, known, SID)).toBe('');
});

test('a link inside an opened file names the file beside it first, then what it names in an answer', () => {
  const known = ['charts/a.svg', 'reports/report.md', 'reports/charts/a.svg', 'logo.png'];
  const from = (href: string) => filePathBeside('reports/report.md', href, known, SID);
  expect(from('charts/a.svg')).toBe('reports/charts/a.svg');
  expect(from('./charts/a.svg')).toBe('reports/charts/a.svg');
  expect(from('/workspace/charts/a.svg')).toBe('charts/a.svg');
  expect(from(`/data/workspaces/${SID}/charts/a.svg`)).toBe('charts/a.svg');
  expect(from('logo.png')).toBe('logo.png');
  expect(from('missing.png')).toBe('');
  expect(filePathBeside('report.md', 'charts/a.svg', known)).toBe('charts/a.svg');
  for (const up of ['../logo.png', '../charts/a.svg', 'charts/../../logo.png', '%2e%2e/logo.png', '..']) expect(from(up)).toBe('');
  for (const away of ['https://elsewhere.example/a.svg', '//elsewhere.example/a.svg', 'data:image/svg+xml,x', '#top', `/data/workspaces/${OTHER}/charts/a.svg`])
    expect(from(away)).toBeNull();
});
