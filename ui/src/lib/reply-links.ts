// How a link in an agent's reply names a file of its own task (#594).
//
// Agents write a file they made as `report.pdf`, `/workspace/report.pdf` or
// `sandbox:/workspace/report.pdf`, and none of those point anywhere as written. They resolve against
// the files the task made: an exact path first, then the same name in any folder, then a folder that
// holds one of them. A name the task did not make stays plain text rather than a link to nothing.
//
// Only the path is decided here. Where it opens is the surface's: the signed-in console reads it with
// the sign-in (TaskThread Md, Playground), a shared view reads it through its own link (share page).

const WS_LINK_RE = /^(?:sandbox:)?\/?(?:workspace\/)?(.+)$/;

/** Whether a link is written as a file of the task's workspace, rather than an address of its own. */
export function isWorkspaceHref(href: string): boolean {
  if (!href || href.startsWith('#')) return false;
  if (/^[a-z][a-z0-9+.-]*:/i.test(href) && !href.startsWith('sandbox:')) return false;
  return href.startsWith('sandbox:') || href.startsWith('/workspace/') || href.startsWith('workspace/')
    || (!href.startsWith('/') && /\.[A-Za-z0-9]{1,8}$/.test(href));
}

/** The link as decoded, or as written when it has a stray %. `./src/index.ts` and `src/./index.ts` name `src/index.ts`. */
function decodedHref(href: string): string {
  let written = href;
  try { written = decodeURIComponent(href); } catch { /* a stray %: the link as written */ }
  return written.replace(/(^|\/)(?:\.\/)+/g, '$1');
}

/** A link names only a file inside the task's folder: a path with a `..` or `.` part names none. */
const outside = (path: string): boolean => path.split('/').some((x) => x === '..' || x === '.');

/** A file of this very task written by its full place on the machine (`/data/workspaces/<the task's id>/a/b.svg`), as
 *  `/workspace/a/b.svg`; any other link, another task's included, as it is. */
function ownPlace(href: string, sid?: string): string {
  const at = sid ? `/data/workspaces/${sid}/` : '';
  const from = href.replace(/^sandbox:/, '');
  return at && from.startsWith(at) ? `/workspace/${from.slice(at.length)}` : href;
}

/** What a reply's link names: null when it is not a file of the workspace (a web address, an anchor,
 *  an address of the console's own), '' when it names a file the task did not make (drawn as plain
 *  text), otherwise the file's path in the workspace. `made`: the paths of the files the task made;
 *  with none known yet, a name is taken as written. `sid`: the task's id, for a file named by its full place. */
export function replyFilePath(link: string | undefined, made: readonly string[] = [], sid?: string): string | null {
  if (!link) return null;
  const href = ownPlace(link, sid);
  const written = decodedHref(href);
  if (!isWorkspaceHref(href)) {
    // Extensionless names are links only when the task actually produced that relative path.
    if (/^(?:[a-z][a-z0-9+.-]*:|[/?#])/i.test(written)) return null;
    if (!made.includes(written)) return null;
    return outside(written) ? '' : written;
  }
  const m = written.match(WS_LINK_RE);
  let path = m ? m[1].replace(/^\/+/, '') : '';
  if (!path) return null;
  if (outside(path)) return '';
  if (made.length) {
    const base = path.split('/').pop() || path;
    const hit = made.find((f) => f === path) || made.find((f) => (f.split('/').pop() || f) === base);
    if (hit) path = hit;
    else {
      // A folder, not just the start of a name: `index.ts` does not hold `index.tsx`.
      const dir = path.replace(/\/+$/, '') + '/';
      if (!made.some((f) => f.startsWith(dir))) return '';
    }
  }
  return path;
}

/** What a link written inside one of the task's own files names (`opened`: that file's path): the file the task made at that
 *  place beside it, then whatever the same link names in an answer. Nothing is reached by going up (`..`). */
export function filePathBeside(opened: string, href: string | undefined, made: readonly string[] = [], sid?: string): string | null {
  const written = decodedHref(href || '');
  if (written && !/^(?:[a-z][a-z0-9+.-]*:|[/?#])/i.test(written)) {
    if (outside(written)) return '';
    const beside = opened.split('/').slice(0, -1).concat(written).join('/');
    if (made.includes(beside)) return beside;
  }
  return replyFilePath(href, made, sid);
}

/** A `sandbox:` link, as some agents write the files they made. Markdown's own sanitizer blanks a
 *  scheme it does not know, so a surface keeps these for replyFilePath to resolve (and never draws one
 *  as written: a name the task did not make is plain text). */
export function isSandboxHref(url: string): boolean {
  return url.startsWith('sandbox:');
}

/** A workspace path as URL path segments, each one escaped. */
export function pathSegments(path: string): string {
  return path.split('/').map(encodeURIComponent).join('/');
}
