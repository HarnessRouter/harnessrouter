// How a record's text is drawn when it is read (RecordDoc), the same as the live editor draws it. An image is never
// loaded by opening a record: a record is written by agents, and a picture could be a tracking pixel. It is a chip with
// its description and the site it comes from, the chip the editor shows (lib/memlive/schema.ts), and when its address
// is http or https the chip links to the picture, so opening it is the reader's choice. Links keep react-markdown's own
// address check.
import { createContext, useContext, type ReactNode } from 'react';
import type { Components } from 'react-markdown';
import { allowedSrc, host } from '@/lib/memlive/addresses';

// a chip inside a link ([![a chart](...)](...)) can't be a link itself: a link in a link is not allowed
const InLink = createContext(false);

export function ImageChip({ src, alt }: { src?: unknown; alt?: unknown }) {
  const inLink = useContext(InLink);
  const address = typeof src === 'string' ? src.trim() : '';
  const words = (typeof alt === 'string' ? alt.trim() : '') || 'Image';
  const linked = allowedSrc(address);
  const site = linked ? host(address) : '';
  const inner = (
    <>
      <span className="mm-img-alt">{words}</span>
      {site ? <span className="mm-img-host">{site}</span> : null}
    </>
  );
  if (!linked || inLink) return <span className="mm-img" title={linked ? address : undefined}>{inner}</span>;
  return <a className="mm-img" href={address} target="_blank" rel="noopener noreferrer nofollow" title={address}>{inner}</a>;
}

/** The one `components` every ReactMarkdown in a record's read view uses. */
export const RECORD_MARKDOWN: Components = {
  img: ({ src, alt }) => <ImageChip src={src} alt={alt} />,
  a: ({ node: _node, children, ...props }) => (
    <InLink.Provider value={true}>
      <a {...props}>{children as ReactNode}</a>
    </InLink.Provider>
  ),
};
