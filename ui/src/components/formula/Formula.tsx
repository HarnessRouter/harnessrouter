// A formula drawn with KaTeX, which comes with this page. One it can't read is shown as it was written.
import { memo, type ComponentPropsWithoutRef } from 'react';
import katex from 'katex';
import { carriedFormula, formulaParts, formulaSource } from '@/lib/formulas';

// links, pictures and HTML commands: KaTeX would print the bare command in place of what it holds
const BLOCKED = /\\(?:href|url|includegraphics|html[A-Za-z]+)/;
// what moves a part of a formula away from its place, or draws a bar: it could stand over the text around the formula
const MOVES = /\\(?:raisebox|[mh]?kern|[mh]skip|[hv]space|rule|(?:math)?[lrc]lap)(?![A-Za-z])|\[\s*-\s*[\d.]+\s*[a-z]{2}\s*\]/;

/** KaTeX escapes what it is given; `trust: false` keeps those commands out of a formula. */
function drawn(written: string): { html: string; display: boolean } | null {
  const { tex, display } = formulaSource(written);
  if (BLOCKED.test(tex) || MOVES.test(tex)) return null;
  try {
    return { display, html: katex.renderToString(tex, { displayMode: display, throwOnError: true, trust: false, strict: 'ignore', maxSize: 20, maxExpand: 300 }) };
  } catch { return null; }
}

export const Formula = memo(function Formula({ written }: { written: string }) {
  const it = drawn(written);
  if (!it) return <span className="formula-source">{written}</span>;
  return <span className={it.display ? 'formula-block' : 'formula'} dangerouslySetInnerHTML={{ __html: it.html }} />;
});

/** The code element of a page whose Markdown went through `withFormulas`. */
export function CodeOrFormula({ node: _node, children, ...rest }: ComponentPropsWithoutRef<'code'> & { node?: unknown }) {
  const written = carriedFormula(children);
  return written === null ? <code {...rest}>{children}</code> : <Formula written={written} />;
}

/** Plain text (no Markdown) with its formulas drawn. */
export function TextWithFormulas({ children }: { children: string }) {
  return <>{formulaParts(children).map((p, i) => (p.formula ? <Formula key={i} written={p.text} /> : p.text))}</>;
}
