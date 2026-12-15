// Which addresses a record's text may keep, for the live editor (schema.ts) and the read view (RecordDoc). No editor
// code here, so the read view can use it without carrying the editor.

/** An address a link may keep. */
export const allowedHref = (url: unknown): boolean => typeof url === 'string' && /^(https?:\/\/|mailto:)/i.test(url.trim());

/** An address an image may name. It is never fetched by opening a record; this keeps odd schemes out of the text and
 *  decides whether the chip may link to the picture. */
export const allowedSrc = (url: unknown): boolean => typeof url === 'string' && /^https?:\/\//i.test(url.trim());

/** The site an address is on ("example.com"), or '' when it has none. */
export const host = (url: string): string => {
  try {
    return new URL(url).host;
  } catch {
    return '';
  }
};
