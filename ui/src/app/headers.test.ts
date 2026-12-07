// The microphone, by response: the console's own pages may ask for it (a voice call on a harness), for themselves
// alone; the relays of what an agent made, a task's files and a kit's framed app may not.
import nextConfig from '../../next.config';

const policyOf = async (source: string) => {
  const rules = await nextConfig.headers!();
  const rule = rules.find((r) => r.source === source);
  return rule?.headers.find((h) => h.key === 'Permissions-Policy')?.value;
};

test('the console’s pages allow the microphone to themselves only', async () => {
  const rules = await nextConfig.headers!();
  const pages = rules[0];
  expect(pages.source.startsWith('/((?!api/share/|api/harness/')).toBe(true);
  expect(await policyOf(pages.source)).toBe('camera=(), microphone=(self), geolocation=()');
});

test('relays, task files and kit apps keep the microphone off', async () => {
  for (const source of ['/api/share/:path*', '/:harness/:sid/workspace/:path*', '/api/harness/:path*', '/data/workspaces/:path*', '/kits/:path*']) {
    expect(await policyOf(source)).toBe('camera=(), microphone=(), geolocation=()');
  }
});
