import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
// Markdown's own package is ESM, which jest doesn't read here: this draws inline code through the page's `code` and leaves the rest
jest.mock('react-markdown', () => ({ __esModule: true, defaultUrlTransform: (v: string) => v,
  default: ({ children, components }: { children: string; components: { code: (p: { children: string }) => import('react').ReactNode } }) =>
    <p>{children.split(/`([^`]+)`/).map((t, i) => (i % 2 ? <components.code key={i}>{t}</components.code> : t))}</p> }));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => null }));

import { Formula, TextWithFormulas } from './Formula';
import { Md } from '@/components/hrui/setup/TaskThread';

const html = (el: React.ReactElement) => renderToStaticMarkup(el);
const md = (text: string) => html(createElement(Md, { text }));

describe('a formula in an answer', () => {
  it('is drawn, on its own line or in the line, and the money beside it stays money', () => {
    const out = md('The cost is $5 and $10.\n\n$$6CO_2 + 6H_2O \\xrightarrow{\\text{light}} C_6H_{12}O_6$$\n\nand \\(a_1\\)');
    expect(out).toContain('The cost is $5 and $10.');
    expect(out.match(/class="formula-block"/g)).toHaveLength(1);
    expect(out.match(/class="formula"/g)).toHaveLength(1);
    expect(out).not.toContain('<code');
  });
  it('that is wrong is shown as it was written', () => {
    expect(html(createElement(Formula, { written: '$$\\frac{a$$' }))).toBe('<span class="formula-source">$$\\frac{a$$</span>');
  });
  it.each(['$\\href{https://a.example}{x}$', '$\\url{https://a.example}$', '$\\htmlClass{b}{x}$', '$\\htmlStyle{color:red}{x}$', '$\\includegraphics{https://a.example/b.png}$',
    '$\\text{<img src=x onerror=alert(1)>}=1$', '$$\\def\\b{\\href{javascript:alert(1)}}\\b{x}$$'])('has no link, picture or HTML: %s', (written) => {
    const tags = html(createElement(Formula, { written })).match(/<[^>]*>/g) || [];
    expect(tags.length).toBeGreaterThan(0);
    expect(tags.filter((t) => /^<(a|img|script)\b|\s(href|src|on\w+|id)=|class="b"|color:red/.test(t))).toEqual([]);
  });
  it.each(['$a\\raisebox{9em}{x}$', '$a\\kern-9em b$', '$$a\\kern-9em b$$', '$a\\mkern-90mu b$', '$a\\mskip 9mu b$', '$a\\hskip-9em b$', '$a\\hspace{-9em}b$', '$a\\hspace*{9em}b$', '$a\\llap{words}$', '$a\\mathllap{b}$',
    '$a\\rule{9em}{9em}$', '$$\\begin{matrix}a\\\\[-9em]b\\end{matrix}$$', '$\\def\\k{\\kern}a\\k-9em b$', '$$\\def\\n{\\\\}\\begin{matrix}a\\n[ -9em ]b\\end{matrix}$$'])('moves nothing over the text around it: %s', (written) => {
    expect(html(createElement(Formula, { written }))).toMatch(/^<span class="formula-source">/);
  });
  it.each(['$a\\,b\\;c\\!d\\quad e$', '$$\\begin{matrix}a\\\\[2pt]b\\end{matrix}$$', '$x = -5cm$', '$x_{-2}$'])('keeps its own spacing: %s', (written) => {
    expect(html(createElement(Formula, { written }))).toMatch(/^<span class="formula/);
    expect(html(createElement(Formula, { written }))).toMatch(/katex/);
  });
  it('that never stops growing is let go', () => {
    const t = Date.now();
    expect(html(createElement(Formula, { written: '$$\\def\\a{\\a\\a}\\a$$' }))).toContain('formula-source');
    expect(Date.now() - t).toBeLessThan(2000);
  });
  it('inside code is code', () => {
    expect(md('`$x^2$`')).toContain('<code>$x^2$</code>');
  });
  it('is drawn in plain text, and nothing else there is read as Markdown', () => {
    const out = html(createElement(TextWithFormulas, null, '**Which** is $CO_2$ for $5?'));
    expect(out).toMatch(/^\*\*Which\*\* is <span class="formula">.* for \$5\?$/);
  });
});
