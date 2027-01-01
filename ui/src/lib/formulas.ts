// Where an answer's text holds formulas: $$…$$ and \[…\] (on a line of their own), \(…\) and $…$ (in the line).
//
// Only a closed formula is one: while an answer is still arriving, the half that is there stays text. Nothing in a code
// block or in inline code is one, and a single $ is one only where it can't be money, a shell variable or a stray sign.

/** Put before a formula's source in the inline code `withFormulas` writes, so that the page's code element knows it. */
const MARK = '\uE000formula:';
const LONGEST = 10_000;

export interface FormulaSource { tex: string; display: boolean }

const OPENS: Record<string, string> = { '\\[': '\\]', '\\(': '\\)', $$: '$$', $: '$' };

/** A formula as it was written, taken apart. */
export function formulaSource(written: string): FormulaSource {
  const open = ['$$', '\\[', '\\(', '$'].find((o) => written.startsWith(o)) || '';
  const tex = written.slice(open.length, written.length - open.length);
  return { tex: tex.replace(/\n[ \t>]*/g, '\n').trim(), display: open === '$$' || open === '\\[' };
}

const MATH = /[\\^_=+<>*/{}|\d-]/;
const words = (s: string) => (s.replace(/\\[A-Za-z]+(\{[^{}]*\})?/g, ' ').match(/[A-Za-z]{4,}/g) || []).length;

/** What stands between the long signs, and is a sentence rather than a formula ("$$ is the process, $$ too"). */
function isProse(s: string): boolean {
  return !s.trim() || (!MATH.test(s) && words(s) > 0) || (!s.includes('\\') && words(s) > 3);
}

/** An angle or a temperature, whose letter may follow at once: $80^\circ$N, $20^{\circ}$C. */
const DEGREES = /^-?\d[\d.,]*\s*\^(?:\\circ|\{\s*\\circ\s*\})$/;

/** What stands between two single $, and can't be anything but a formula. */
function isInlineMath(s: string): boolean {
  if (/^\s|\s$/.test(s) || isProse(s)) return false;
  if (/^\d/.test(s)) return /[\\^_=]/.test(s) || /^\d+[a-z]\b\s*[-+*/<>]/.test(s) || /^\d+\s*[-+*/<>]\s*[a-z]\b/.test(s);
  if (/^\w*[A-Za-z]{2,}_[A-Za-z]\w+$/.test(s) || /^[A-Za-z0-9]{4,}$/.test(s)) return false;   // a name, not a formula
  return /[\\^_=+<>]/.test(s) || /^[A-Za-z]'*(\([^()]*\))?$/.test(s) || /^-?[A-Za-z0-9]{1,3}$/.test(s) || /^[A-Za-z]\s*[-*/]\s*\w{1,3}$/.test(s);
}

/** The place of `close` from `from` on, a backslash and what follows it read as one; -1 where there is none. */
function closing(text: string, from: number, close: string, end: number): number {
  for (let i = from; i < end; i += 1) {
    if (text.startsWith(close, i)) return i;
    if (text[i] === '\\') i += 1;
  }
  return -1;
}

const FENCE = /^(?:[ \t>]|[-*+][ \t]|\d+[.)][ \t])*(`{3,}|~{3,})/;
const ITEM = /^[ \t>]*(?:[-*+]|\d+[.)])[ \t]/;

/** The text in pieces: plain ones, and the formulas as they were written. */
export function formulaParts(text: string): { text: string; formula: boolean }[] {
  const out: { text: string; formula: boolean }[] = [];
  let kept = 0;
  let fence = '';
  let blank = true;
  let list = false;
  let i = 0;
  const lineEnd = (at: number) => { const n = text.indexOf('\n', at); return n < 0 ? text.length : n; };
  while (i < text.length) {
    if (i === 0 || text[i - 1] === '\n') {
      const end = lineEnd(i);
      const line = text.slice(i, end);
      const mark = FENCE.exec(line)?.[1];
      if (fence) {
        if (mark && mark[0] === fence[0] && mark.length >= fence.length && /^[ \t>]*[`~]+[ \t]*$/.test(line)) fence = '';
        i = end + 1; blank = true; continue;
      }
      if (mark && !(mark[0] === '`' && line.slice(line.indexOf(mark) + mark.length).includes('`'))) { fence = mark; i = end + 1; continue; }
      if (ITEM.test(line)) list = true;
      else if (line.trim() && !/^[ \t]/.test(line) && blank) list = false;
      if (!list && blank && /^(?: {4}|\t)/.test(line) && line.trim()) { i = end + 1; continue; }   // an indented code block
      blank = !line.trim();
    }
    const c = text[i];
    if (c === '`') {
      const run = /^`+/.exec(text.slice(i, i + 64))?.[0] || '`';
      const rest = new RegExp(`(?<!\`)${run}(?!\`)`, 'g');
      rest.lastIndex = i + run.length;
      const close = rest.exec(text);
      const para = text.indexOf('\n\n', i);
      i = close && (para < 0 || close.index < para) ? close.index + run.length : i + run.length;
      continue;
    }
    const open = c === '\\' ? text.slice(i, i + 2) : c === '$' ? /^\$+/.exec(text.slice(i, i + 64))?.[0] || '$' : '';
    if (!open) { i += 1; continue; }
    const close = OPENS[open];
    const from = i + open.length;
    if (close) {
      const limit = open === '$' ? lineEnd(from) : Math.min(text.length, from + LONGEST + close.length);
      const at = open === '$' && /[\w$/.=&?%]/.test(text[i - 1] || ' ') ? -1 : closing(text, from, close, limit);
      const inner = at < 0 ? '' : text.slice(from, at);
      const after = text[at + close.length] || '';
      const fits = at >= 0 && !/\n[ \t>]*\n|```|~~~/.test(inner)
        && (open === '$' ? (!/[\w$]/.test(after) || (DEGREES.test(inner) && /[A-Za-z]/.test(after))) && isInlineMath(inner) : !isProse(inner) && !(open === '\\[' && after === '('));
      if (fits) {
        if (i > kept) out.push({ text: text.slice(kept, i), formula: false });
        i = at + close.length;
        out.push({ text: text.slice(kept = from - open.length, i), formula: true });
        kept = i;
        continue;
      }
    }
    i = from;
  }
  if (kept < text.length) out.push({ text: text.slice(kept), formula: false });
  return out;
}

/** Markdown with every formula as inline code that carries its source, encoded: Markdown then has nothing in it to read
 *  (an underscore, a |, a line's >), and a page that doesn't know the mark is the only one to show it. */
export function withFormulas(text: string): string {
  if (!/\$|\\[([]/.test(text)) return text;
  try {
    return formulaParts(text).map((p) => (p.formula ? `\`${MARK}${encodeURIComponent(p.text)}\`` : p.text)).join('');
  } catch { return text; }   // half a character, where an answer still arriving was cut inside one
}

/** The formula an inline code element carries, as it was written, or null. */
export function carriedFormula(code: unknown): string | null {
  if (typeof code !== 'string' || !code.startsWith(MARK)) return null;
  try { return decodeURIComponent(code.slice(MARK.length)); } catch { return null; }
}
