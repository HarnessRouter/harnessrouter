// A record's read view never loads a picture: an image is the editor's chip, a link to the picture only when its
// address is http or https, and never an <img>.
import { createElement, type ReactElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

import { ImageChip, RECORD_MARKDOWN } from './recordMarkdown';

const img = RECORD_MARKDOWN.img as (p: { src?: string; alt?: string }) => ReactElement;
const a = RECORD_MARKDOWN.a as (p: { href?: string; children?: unknown }) => ReactElement;
const html = (el: ReactElement) => renderToStaticMarkup(el);

describe('a record image in the read view', () => {
  it('is a chip linking to the picture, never an <img>', () => {
    const out = html(img({ src: 'https://example.com/c.png', alt: 'a chart' }));
    expect(out).not.toMatch(/<img/i);
    expect(out).toMatch(/^<a class="mm-img" href="https:\/\/example.com\/c.png"/);
    const rel = /rel="([^"]+)"/.exec(out)?.[1] || '';
    expect(rel).toContain('noopener');
    expect(rel).toContain('nofollow');
    expect(out).toContain('target="_blank"');
    expect(out).toContain('<span class="mm-img-alt">a chart</span>');
    expect(out).toContain('<span class="mm-img-host">example.com</span>');
  });

  it('is a plain chip with no link for any other address', () => {
    for (const src of ['data:image/png;base64,AAAA', 'javascript:alert(1)', '', 'ftp://example.com/c.png']) {
      const out = html(img({ src, alt: 'x' }));
      expect(out).not.toMatch(/<img/i);
      expect(out).not.toMatch(/<a\b/);
      expect(out).not.toContain('href');
      expect(out).toMatch(/^<span class="mm-img"/);
    }
  });

  it('says Image when it has no description', () => {
    expect(html(createElement(ImageChip, { src: 'https://example.com/c.png' }))).toContain('<span class="mm-img-alt">Image</span>');
  });

  it('is not a link inside a link', () => {
    const out = html(a({ href: 'https://example.com/page', children: img({ src: 'https://example.com/c.png', alt: 'a chart' }) }));
    expect(out.match(/<a\b/g)).toHaveLength(1);
    expect(out).toContain('href="https://example.com/page"');
    expect(out).not.toMatch(/<img/i);
  });
});
