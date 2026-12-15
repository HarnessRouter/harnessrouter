// A record's text and its live document, pinned on rich Markdown. When anyone edits a record live, its whole text
// is written back from the document (hub.ts save), so whatever the document can't hold is lost from the record:
// before schema.ts, a link lost its address, images and tables vanished and a code block lost its language.
import { generateHTML, generateJSON } from '@tiptap/html';
import * as Y from 'yjs';

import { normal, readBody, writeBody } from './convert';
import { allowedHref, allowedSrc, codeLanguage, recordExtensions } from './schema';

const RICH = [
  '# Release notes',
  '',
  'Some **bold**, some *italic*, some `code`, a [link](https://example.com/a?b=c) and a [titled one](https://example.com/t "The title").',
  '',
  'A bare address https://example.com/docs stays bare, and so does mail@example.com.',
  '',
  '## Lists',
  '',
  '- one',
  '- two',
  '  - two and a half',
  '- three',
  '',
  '1. first',
  '2. second',
  '',
  '> A quote.',
  '',
  '```python',
  'def f(x):',
  '    return x * 2',
  '```',
  '',
  '---',
  '',
  '| Name | Count |',
  '| --- | --- |',
  '| apples | 3 |',
  '| a \\| b | **4** |',
  '',
  'A picture: ![a chart of usage](https://example.com/chart.png) in a line.',
  '',
  'The end.',
].join('\n');

const live = (md: string) => {
  const doc = new Y.Doc();
  writeBody(doc, md, 'test');
  return readBody(doc);
};

describe('record text and live document', () => {
  it('keeps rich Markdown exactly: links, lists, a code language, a table, an image', () => {
    expect(normal(RICH)).toBe(RICH);
  });

  it('reads back from a live document what was written into it', () => {
    expect(live(RICH)).toBe(RICH);
  });

  it('is stable: what it gives back converts to itself', () => {
    expect(normal(normal(RICH))).toBe(normal(RICH));
  });

  it('keeps two paragraphs in one list item apart', () => {
    const md = '- first line\n\n  second paragraph\n- next';
    expect(normal(md)).toContain('first line\n\n  second paragraph');
  });

  it('keeps an ordered list that starts later', () => {
    expect(normal('3. three\n4. four')).toBe('3. three\n4. four');
  });

  it('refuses a link to anything but http, https or mail: the words stay, the address goes', () => {
    for (const bad of ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,<b>x</b>', 'vbscript:msgbox(1)']) {
      const out = normal(`[click me](${bad})`);
      expect(out).toContain('click me');
      expect(out.toLowerCase()).not.toContain(bad.slice(0, 5).toLowerCase());
    }
    expect(normal('[mail](mailto:a@example.com)')).toBe('[mail](mailto:a@example.com)');
  });

  it('refuses an image that is not an http or https address', () => {
    expect(normal('![x](data:image/png;base64,AAAA)')).not.toContain('data:');
    expect(normal('![x](javascript:alert(1))')).not.toContain('javascript');
  });

  it('keeps a code language only when it is a short name', () => {
    const el = (cls: string) => ({ childNodes: [{ nodeName: 'CODE', getAttribute: () => cls }] });
    expect(codeLanguage(el('language-ts'))).toBe('ts');
    expect(codeLanguage(el('language-c++'))).toBe('c++');
    expect(codeLanguage(el('language-a`b'))).toBeNull();
    expect(codeLanguage(el(''))).toBeNull();
  });

  it('draws an image in the editor as a chip, never an <img>, and a chip pastes back as the same image', () => {
    const editorList = recordExtensions({ editor: true });
    const json = generateJSON('<p>see <img src="https://example.com/c.png" alt="a chart"> here</p>', recordExtensions());
    const html = generateHTML(json, editorList);
    expect(html).not.toMatch(/<img/i);
    expect(html).toContain('data-mm-img');
    expect(html).toContain('a chart');
    expect(html).toContain('example.com');
    const back = generateJSON(html, editorList);
    expect(JSON.stringify(back)).toContain('"src":"https://example.com/c.png"');
    expect(JSON.stringify(back)).toContain('"alt":"a chart"');
  });

  it('names the addresses it allows', () => {
    expect(allowedHref('https://x.y')).toBe(true);
    expect(allowedHref('mailto:a@x.y')).toBe(true);
    expect(allowedHref(' javascript:alert(1)')).toBe(false);
    expect(allowedSrc('http://x.y/a.png')).toBe(true);
    expect(allowedSrc('data:image/png;base64,AA')).toBe(false);
  });

  it('keeps backslashes and pipes in a table cell (turndown escapes a backslash before the cell rule escapes a pipe)', () => {
    const head = '| h1 | h2 |\n| --- | --- |\n';
    for (const row of ['| a\\\\b | c |', '| a\\\\\\| b | c |', '| ends with \\\\ | c |', '| a \\| b | c |']) {
      expect(normal(head + row)).toBe(head + row);
    }
  });
});
