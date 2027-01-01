// The end of a conversation stays in sight when its room gets smaller. A question's card takes its place beside the
// composer and shortens the scroller above it; the chat follows its content only, and reads the scroll event that comes
// after as a person scrolling up. It then stops following, with the answer just written below the edge.

/** as the chat's own follow: this near the end still counts as at it */
const NEAR = 80;

/** Keeps `sc` at its end when it gets shorter, if it was there before; one a person has scrolled up stays where it is.
 *  Returns the way to let go. */
export function keepEnd(sc: HTMLElement): () => void {
  if (typeof ResizeObserver === 'undefined') return () => {};
  let room = sc.clientHeight, at = true;
  const near = () => sc.scrollHeight - sc.scrollTop - sc.clientHeight < NEAR;
  // a scroll event under a height not seen yet says nothing about the person: the observer below settles it
  const moved = () => { if (sc.clientHeight === room) at = near(); };
  const ro = new ResizeObserver(() => {
    const less = sc.clientHeight < room;
    room = sc.clientHeight;
    if (less && at) sc.scrollTop = sc.scrollHeight; else at = near();
  });
  at = near();
  sc.addEventListener('scroll', moved, { passive: true });
  ro.observe(sc);
  return () => { ro.disconnect(); sc.removeEventListener('scroll', moved); };
}
