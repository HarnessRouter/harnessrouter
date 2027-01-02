import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { carriedFormula, formulaParts, formulaSource, withFormulas } from './formulas';

const found = (text: string) => formulaParts(text).filter((p) => p.formula).map((p) => p.text);

// The same sentences are kept for every page that draws answers.
const FORMULAS: [string, string[]][] = [
  ['In short: $$6CO_2 + 6H_2O \\xrightarrow{\\text{light}} C_6H_{12}O_6 + 6O_2$$', ['$$6CO_2 + 6H_2O \\xrightarrow{\\text{light}} C_6H_{12}O_6 + 6O_2$$']],
  ['$$\nx = \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}\n$$', ['$$\nx = \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}\n$$']],
  ['\\[ E = mc^2 \\] and \\(a_1\\) too', ['\\[ E = mc^2 \\]', '\\(a_1\\)']],
  ['\\[\\begin{pmatrix} a & b \\\\[2pt] c & d \\end{pmatrix}\\]', ['\\[\\begin{pmatrix} a & b \\\\[2pt] c & d \\end{pmatrix}\\]']],
  ['The square $x^2$, the point $(a, b)=c$, a side $n$, the area $\\pi r^2$.', ['$x^2$', '$(a, b)=c$', '$n$', '$\\pi r^2$']],
  ['It costs $5, and $x^2$ is a square.', ['$x^2$']],
  ['$CO_2$, $H_2O$ and $NaHCO_3$', ['$CO_2$', '$H_2O$', '$NaHCO_3$']],
  ['- **Rule:** $f(x)$\n- $2x + 3 = 7$', ['$f(x)$', '$2x + 3 = 7$']],
  ['| a | $|x|^2$ |', ['$|x|^2$']],
  ['At $80^\\circ$N it is $-5^{\\circ}$C, at $23.5^\\circ$ not.', ['$80^\\circ$', '$-5^{\\circ}$', '$23.5^\\circ$']],
  ['> $$\n> a^2\n> $$', ['$$\n> a^2\n> $$']],
  ['1. First:\n\n    $$a+b$$', ['$$a+b$$']],
  ['Prices: $$y = 5\\$$$ done', ['$$y = 5\\$$$']],
];
const TEXT = [
  'It costs $5 and $10.', '$5-$10', '$5, $10 or $15', 'from $5 to $10/month', 'US$5 and US$10', '$1,000 and $2,000', 'between $5k and $10k', '5$ and 10$',
  'Set $HOME and $PATH.', '$HOME/$PATH', 'echo $USER$', '$MY_VAR$', '$$ is the process, and $$ is it again', 'https://a.example/?a=$b$&c=$d$',
  'In code: `$x^2$` and `` $$y$$ ``', '```\n$$x^2$$\n```', '```tex\n\\[ x \\]\n', '~~~\n$a^2$\n~~~', '- item\n  ```\n  $x^2$\n  ```', 'Text\n\n    $$a^2$$\n',
  '$5^2$a', '$80^\\circ$5', 'between $5 and 80^\\circ$N', 'a \\$5 and \\$6 b', '\\\\[x^2\\\\]', '\\[a note\\]', '\\[link\\](https://a.example)', '- \\[ \\] to do', '\\(see below\\)', '$ x^2 $', '$x\n$', '$$$x^2$$$', '',
  // half of it is there
  'So $$6CO_2 + 6H', 'So $$x^2$', 'So \\[ x^2', 'So \\( x^2 \\', 'So $x^2', '$$\na\n\nb\n$$',
];

describe('what is a formula in an answer', () => {
  it.each(FORMULAS)('%j', (text, want) => {
    expect(found(text)).toEqual(want);
    expect(formulaParts(text).map((p) => p.text).join('')).toBe(text);
  });
  it.each(TEXT)('text: %j', (text) => {
    expect(found(text)).toEqual([]);
    expect(withFormulas(text)).toBe(text);
  });
  it('takes a formula apart', () => {
    expect(formulaSource('$$\n> a\n> b\n$$')).toEqual({ tex: 'a\nb', display: true });
    expect(formulaSource('\\(x\\)')).toEqual({ tex: 'x', display: false });
    expect(formulaSource('\\[x\\]')).toEqual({ tex: 'x', display: true });
  });
  it('carries the source through Markdown whole', () => {
    const text = '$$a_b | `c` * "d" \\{ é$$';
    const code = /^`(.*)`$/.exec(withFormulas(text))?.[1];
    expect(code).not.toMatch(/[|` ]/);
    expect(carriedFormula(code)).toBe(text);
    expect(carriedFormula('x')).toBeNull();
    expect(carriedFormula('\uE000formula:%')).toBeNull();
  });
  it('leaves a text alone that was cut inside a character', () => {
    expect(withFormulas('$$a = \\text{\uD83D}$$')).toBe('$$a = \\text{\uD83D}$$');
  });
  it('is asked for only where the page also draws what it writes', () => {
    const files = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)]));
    const users = files(join(__dirname, '..')).filter((f) => /\.tsx$/.test(f) && !/\.test\./.test(f) && readFileSync(f, 'utf8').includes('withFormulas('));
    expect(users.length).toBeGreaterThanOrEqual(2);   // an answer (an opened file is drawn by the same), a shared task
    expect(users.filter((f) => !/code: CodeOrFormula\b/.test(readFileSync(f, 'utf8')))).toEqual([]);
  });
  it('reads a long answer in no time, closed or not', () => {
    // the processor's time, not the clock's: a busy machine is not a slow rule
    const t = process.cpuUsage();
    for (const s of ['$', '$$', '\\[', '\\(', '`', '$x ', '$$x ']) formulaParts(s.repeat(10_000));
    const used = process.cpuUsage(t);
    expect((used.user + used.system) / 1000).toBeLessThan(3000);
  });
});
