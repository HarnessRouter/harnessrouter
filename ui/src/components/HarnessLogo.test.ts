import fs from 'fs';
import path from 'path';
import { harnessLogoSrc } from './HarnessLogo';

// Every base of open source 0.37.0's batch, and those since (0.44.0's Z Code and JiuwenSwarm, 0.45.0's fx, 0.47.0's Dassi, 0.48.0's DeepTutor), draws its
// own mark, and the file the map names is there.
test.each(['vibe', 'docker-agent', 'fast-agent', 'dcode', 'zcode', 'jiuwenswarm', 'fx', 'dassi', 'deeptutor'])('%s has a mark that exists', (id) => {
  const src = harnessLogoSrc(id);
  expect(src).toMatch(/^\/logos\/.+\.(svg|png)$/);
  expect(fs.existsSync(path.join(__dirname, '..', '..', 'public', src))).toBe(true);
});

// ViMax's mark is near-black, so it comes as a pair: the dark theme's file is there too, and the stylesheet swaps to it.
test('vimax has a mark, and the one a dark theme draws', () => {
  expect(harnessLogoSrc('vimax')).toBe('/logos/vimax.svg');
  const pub = path.join(__dirname, '..', '..', 'public', 'logos');
  expect(fs.existsSync(path.join(pub, 'vimax.svg'))).toBe(true);
  expect(fs.existsSync(path.join(pub, 'vimax-dark.svg'))).toBe(true);
  const css = fs.readFileSync(path.join(__dirname, 'hrui', 'hrui.css'), 'utf8');
  expect(css).toContain('#hrui[data-theme="dark"] img[src="/logos/vimax.svg"]{content:url(/logos/vimax-dark.svg)}');
  expect(css).toContain('#hrui:not([data-theme="light"]) img[src="/logos/vimax.svg"]{content:url(/logos/vimax-dark.svg)}');
});

// TradingAgents' mark has pale dots for a light surface and grey ones for a dark one, so it comes as a pair too.
test('tradingagents has a mark, and the one a dark theme draws', () => {
  expect(harnessLogoSrc('tradingagents')).toBe('/logos/tradingagents.svg');
  const pub = path.join(__dirname, '..', '..', 'public', 'logos');
  expect(fs.existsSync(path.join(pub, 'tradingagents.svg'))).toBe(true);
  expect(fs.existsSync(path.join(pub, 'tradingagents-dark.svg'))).toBe(true);
  const css = fs.readFileSync(path.join(__dirname, 'hrui', 'hrui.css'), 'utf8');
  expect(css).toContain('#hrui[data-theme="dark"] img[src="/logos/tradingagents.svg"]{content:url(/logos/tradingagents-dark.svg)}');
  expect(css).toContain('#hrui:not([data-theme="light"]) img[src="/logos/tradingagents.svg"]{content:url(/logos/tradingagents-dark.svg)}');
});

test('a base with no mark draws none', () => {
  expect(harnessLogoSrc('no-such-base')).toBe('');
});
