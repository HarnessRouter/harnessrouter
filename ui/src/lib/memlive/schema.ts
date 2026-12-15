// What a live record can hold: ONE list, used by the editor in the browser (editor/DocEditor.tsx) and by the text
// conversion on the server (convert.ts). What the server builds is exactly what the editor reads, and when someone
// edits, the whole text is written back from the document, so anything this list can't hold is lost from the record.
// It used to be StarterKit alone: a link kept its words and lost its address, images and tables vanished, and a code
// block lost its language. Now each has a place.
//
// A record is written by agents, so what it says is not trusted:
//   - a link keeps only an http, https or mailto address; anything else (javascript:, data:, vbscript:...) is
//     refused and stays as plain words;
//   - an image is never loaded in the viewer's browser (an agent could plant a tracking picture): the editor shows
//     it as a chip with its description and the site it comes from, and the text keeps ![description](address).
import { mergeAttributes, type Extensions } from '@tiptap/core';
import CodeBlock from '@tiptap/extension-code-block';
import Image from '@tiptap/extension-image';
import Link from '@tiptap/extension-link';
import Table from '@tiptap/extension-table';
import TableCell from '@tiptap/extension-table-cell';
import TableHeader from '@tiptap/extension-table-header';
import TableRow from '@tiptap/extension-table-row';
import StarterKit from '@tiptap/starter-kit';

import { allowedHref, allowedSrc, host } from './addresses';

export { allowedHref, allowedSrc };
/** A code block's language: a short name, so it can't break out of the fence line it is written on. */
const LANGUAGE = /^[A-Za-z0-9_+#.-]{1,32}$/;

type El = { nodeName?: string; childNodes?: ArrayLike<El>; getAttribute?(name: string): string | null };

/** The language of <pre><code class="language-x">. Read through childNodes and getAttribute, which the server's
 *  small DOM has as well as the browser (it has no firstElementChild, so the stock rule never found one there). */
export const codeLanguage = (pre: El): string | null => {
  const kids = Array.from(pre.childNodes || []);
  const code = kids.find((k) => String(k.nodeName || '').toUpperCase() === 'CODE');
  const cls = code?.getAttribute?.('class') || '';
  const name = cls.split(/\s+/).find((c) => c.startsWith('language-'))?.slice('language-'.length) || '';
  return LANGUAGE.test(name) ? name : null;
};

const RecordCodeBlock = CodeBlock.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      language: { default: null, parseHTML: (el: HTMLElement) => codeLanguage(el as unknown as El), rendered: false },
    };
  },
});

const RecordLink = Link.extend({
  // a title ([words](address "title")) is part of what was written
  addAttributes() {
    return { ...this.parent?.(), title: { default: null } };
  },
}).configure({
  openOnClick: false,
  autolink: false,
  linkOnPaste: false,
  isAllowedUri: (url) => allowedHref(url),
  HTMLAttributes: { rel: 'noopener noreferrer nofollow', target: '_blank' },
});

// One image node for both sides; only how it is drawn differs. The server draws <img> for the text conversion, which
// turns it back into ![description](address). The editor draws a chip, and that IS its rendering (not a node view
// put on top): the editor's first paint happens before any node view is installed, so an <img> there would already
// have fetched the address. The chip carries the address and description, so a cut and paste inside the editor keeps
// the image.
const RecordImage = (editor: boolean) =>
  Image.extend({
    parseHTML() {
      return [
        { tag: 'img[src]', getAttrs: (el) => (allowedSrc((el as HTMLElement).getAttribute('src')) ? null : false) },
        {
          tag: 'span[data-mm-img]',
          getAttrs: (el) => {
            const src = (el as HTMLElement).getAttribute('data-src');
            return allowedSrc(src) ? { src, alt: (el as HTMLElement).getAttribute('data-alt') || null } : false;
          },
        },
      ];
    },
    renderHTML({ node, HTMLAttributes }) {
      if (!editor) return ['img', mergeAttributes(HTMLAttributes)];
      const src = String(node.attrs.src || '');
      const alt = String(node.attrs.alt || '').trim();
      const site = host(src);
      return [
        'span',
        { class: 'mm-img', 'data-mm-img': '', 'data-src': src, 'data-alt': alt, title: src, contenteditable: 'false' },
        ['span', { class: 'mm-img-alt' }, alt || 'Image'],
        ...(site ? [['span', { class: 'mm-img-host' }, site]] : []),
      ];
    },
  }).configure({ inline: true, allowBase64: false });

/** The record's content, the same schema on both sides. The editor passes { editor: true } (it draws an image as a
 *  chip) and adds its own (placeholder, collaboration) after these. */
export const recordExtensions = ({ editor = false }: { editor?: boolean } = {}): Extensions => [
  StarterKit.configure({ history: false, codeBlock: false }),
  RecordCodeBlock,
  RecordLink,
  RecordImage(editor),
  Table.configure({ resizable: false }),
  TableRow,
  TableHeader,
  TableCell,
];
