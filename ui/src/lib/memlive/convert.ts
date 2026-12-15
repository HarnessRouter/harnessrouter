// A record's text and its live document, one way and the other. Server only. Markdown is what a record keeps and an
// agent writes; a Y.Doc is what people edit together. The body is the fragment the editor binds to, under the same
// schema the editor uses, so what this builds is what the editor reads. The title is plain text beside it.
import { getSchema } from '@tiptap/core';
import { generateHTML, generateJSON } from '@tiptap/html';
import { Node as PmNode } from '@tiptap/pm/model';
import { marked } from 'marked';
import TurndownService, { type RuleNode } from 'turndown';
import { updateYFragment, yXmlFragmentToProsemirrorJSON } from 'y-prosemirror';
import * as Y from 'yjs';

import { recordExtensions } from './schema';

// the editor's own list (schema.ts): a record holds here exactly what the editor can hold
const EXTENSIONS = recordExtensions();
const SCHEMA = getSchema(EXTENSIONS);
export const BODY = 'default';
export const TITLE = 'title';

const turndown = new TurndownService({ headingStyle: 'atx', codeBlockStyle: 'fenced', bulletListMarker: '-', emDelimiter: '*', strongDelimiter: '**', hr: '---' });
turndown.addRule('fencedWithLanguage', {
  filter: (node) => node.nodeName === 'PRE' && node.firstChild?.nodeName === 'CODE',
  replacement: (_c, node) => {
    const code = node.firstChild as unknown as { getAttribute(a: string): string | null; textContent: string };
    const lang = /language-([A-Za-z0-9_+#.-]{1,32})(\s|$)/.exec(code.getAttribute('class') || '')?.[1] || '';
    return `\n\n\`\`\`${lang}\n${code.textContent.replace(/\n$/, '')}\n\`\`\`\n\n`;
  },
});

// Lists stay tight, as agents write them: "- one" on its own line, with no blank line between items. The editor
// keeps an item's words in a paragraph; that paragraph is the item's line. Two paragraphs in one item keep the blank
// line between them, so nothing is run together.
const isList = (n: RuleNode | null | undefined) => !!n && (n.nodeName === 'UL' || n.nodeName === 'OL');
turndown.addRule('itemParagraph', {
  filter: (node) => node.nodeName === 'P' && node.parentNode?.nodeName === 'LI',
  replacement: (content, node) => (node.nextSibling && !isList(node.nextSibling) ? `${content}\n\n` : content),
});
turndown.addRule('tightListItem', {
  filter: (node) => node.nodeName === 'LI',
  replacement: (content, node) => {
    const parent = node.parentNode;
    let marker = '- ';
    if (parent?.nodeName === 'OL') {
      const start = Number(parent.getAttribute('start')) || 1;
      marker = `${start + Array.prototype.indexOf.call(parent.children, node)}. `;
    }
    const body = content.replace(/^\n+/, '').replace(/\n+$/, '').replace(/\n/g, `\n${' '.repeat(marker.length)}`);
    return marker + body + (node.nextSibling ? '\n' : '');
  },
});

// A link whose words are its own address (a bare address in the text, which Markdown links by itself) goes back as
// the bare address, so saving never turns "see https://x.y" into "see [https://x.y](https://x.y)".
turndown.addRule('bareAddress', {
  filter: (node) => {
    if (node.nodeName !== 'A' || node.getAttribute('title')) return false;
    const href = node.getAttribute('href') || '';
    const words = node.textContent || '';
    return !!href && (words === href || `mailto:${words}` === href);
  },
  replacement: (_content, node) => node.textContent || '',
});

// Tables as Markdown tables. The first row is the heading row (Markdown has no table without one); a cell is one line,
// and a | in it is escaped. The editor's column sizes (<colgroup>) are not part of the text.
const tableOf = (node: RuleNode): RuleNode | null => {
  let n: RuleNode | null = node.parentNode;
  while (n && n.nodeName !== 'TABLE') n = n.parentNode;
  return n;
};
const firstRow = (table: RuleNode | null): RuleNode | null => {
  const walk = (n: RuleNode): RuleNode | null => {
    for (const k of Array.from(n.childNodes || [])) {
      if (k.nodeName === 'TR') return k;
      if (k.nodeName === 'THEAD' || k.nodeName === 'TBODY' || k.nodeName === 'TFOOT') {
        const r = walk(k);
        if (r) return r;
      }
    }
    return null;
  };
  return table ? walk(table) : null;
};
const isCell = (n: RuleNode) => n.nodeName === 'TD' || n.nodeName === 'TH';
turndown.addRule('tableCell', {
  filter: (node) => isCell(node),
  replacement: (content, node) => {
    const first = Array.from(node.parentNode?.childNodes || []).filter(isCell)[0] === node;
    return `${first ? '| ' : ' '}${content.replace(/\s*\n+\s*/g, ' ').trim().replace(/\|/g, '\\|')} |`;
  },
});
turndown.addRule('tableRow', {
  filter: (node) => node.nodeName === 'TR',
  replacement: (content, node) => {
    if (firstRow(tableOf(node)) !== node) return `\n${content}`;
    const cells = Array.from(node.childNodes || []).filter(isCell).length;
    return `\n${content}\n|${' --- |'.repeat(cells)}`;
  },
});
turndown.addRule('tableParts', {
  filter: (node) => ['THEAD', 'TBODY', 'TFOOT'].includes(node.nodeName),
  replacement: (content) => content,
});
turndown.addRule('tableColumns', {
  filter: (node) => node.nodeName === 'COLGROUP' || node.nodeName === 'COL',
  replacement: () => '',
});
turndown.addRule('table', {
  filter: (node) => node.nodeName === 'TABLE',
  replacement: (content) => `\n\n${content.replace(/^\n+/, '').replace(/\n+$/, '')}\n\n`,
});

// Markdown's HTML ends every code block's text with a newline; a code block keeps every character, so that newline
// would show as an empty last line in the editor. The text written back is the same either way.
const html = (md: string) => (marked.parse(md || '', { async: false, gfm: true, breaks: false }) as string).replace(/\n<\/code><\/pre>/g, '</code></pre>');
const toPm = (md: string) => generateJSON(html(md) || '<p></p>', EXTENSIONS);
const toMd = (json: Parameters<typeof generateHTML>[0]) => turndown.turndown(generateHTML(json, EXTENSIONS) || '').replace(/\n{3,}/g, '\n\n').replace(/[ \t]+\n/g, '\n').trim();

/** Text as the editor would give it back, so that comparing two texts compares what they say. */
export const normal = (md: string): string => toMd(toPm(md));

export const readBody = (doc: Y.Doc): string => toMd(yXmlFragmentToProsemirrorJSON(doc.getXmlFragment(BODY)) as Parameters<typeof generateHTML>[0]);
export const readTitle = (doc: Y.Doc): string => doc.getText(TITLE).toString();

export interface Touched { text: Y.XmlText | null }

/** Turn the body into this text by changing only what differs, so a person typing elsewhere isn't disturbed and
 *  what changed reads as a peer's edit. Says where the first change landed. */
export function writeBody(doc: Y.Doc, md: string, origin: unknown): Touched {
  const frag = doc.getXmlFragment(BODY);
  const before = frag.toArray().map((x) => x.toString());
  const pm = PmNode.fromJSON(SCHEMA, toPm(md));
  doc.transact(() => updateYFragment(doc, frag, pm, { mapping: new Map(), isOMark: new Map() }), origin);
  const after = frag.toArray();
  const at = after.findIndex((x, i) => x.toString() !== before[i]);
  return { text: at < 0 ? null : lastText(after[at]) };
}

function lastText(node: unknown): Y.XmlText | null {
  if (node instanceof Y.XmlText) return node;
  if (node instanceof Y.XmlElement || node instanceof Y.XmlFragment) {
    const kids = node.toArray();
    for (let i = kids.length - 1; i >= 0; i -= 1) {
      const t = lastText(kids[i]);
      if (t) return t;
    }
  }
  return null;
}

export function writeTitle(doc: Y.Doc, next: string, origin: unknown): void {
  const t = doc.getText(TITLE);
  const cur = t.toString();
  if (cur === next) return;
  let s = 0;
  while (s < cur.length && s < next.length && cur[s] === next[s]) s += 1;
  let e = 0;
  while (e < cur.length - s && e < next.length - s && cur[cur.length - 1 - e] === next[next.length - 1 - e]) e += 1;
  doc.transact(() => {
    if (cur.length - s - e) t.delete(s, cur.length - s - e);
    if (next.length - s - e) t.insert(s, next.slice(s, next.length - e));
  }, origin);
}
