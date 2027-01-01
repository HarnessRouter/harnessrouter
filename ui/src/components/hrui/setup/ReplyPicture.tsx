'use client';
// A picture of the task, drawn where the answer names it: `![the orbit](pictures/orbit.png)`. A bare
// src carries no sign-in, so the file is read as its card reads it and shown from what came back. A
// file that is not a picture, or can't be read (the answer names it before it is written), leaves
// its description as text: a broken picture says nothing.
import { useEffect, useState } from 'react';
import { fetchFileBlob } from '@/lib/chat';
import { pathSegments } from '@/lib/reply-links';

const SHOWN = /\.(png|jpe?g|gif|webp|avif|bmp|svg)$/i;
const SHOWN_MAX = 16 * 1024 * 1024;

/** An SVG as a data address, never an object url: opened by itself in a tab, an object url is a page of the console's
 *  own origin and would run the file's scripts there. */
const svgAddress = async (b: Blob) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(await b.text())}`;

export function ReplyPicture({ sid, path, alt, made, onOpen }: {
  sid: string; path: string; alt?: string;
  /** the task's record lists the file: read again then, for a picture named before it was there */
  made?: boolean;
  onOpen?: () => void;
}) {
  const [got, setGot] = useState({ sid: '', path: '', src: '' });   // with the task and file it is of: another one's picture is never shown in its place
  const src = got.sid === sid && got.path === path ? got.src : '';
  useEffect(() => {
    if (!SHOWN.test(path)) return undefined;
    let alive = true, obj = '';
    fetchFileBlob(`/api/harness/a/${encodeURIComponent(sid)}/${pathSegments(path)}`).then(async (b) => {
      if (b.size > SHOWN_MAX) return;
      const address = /\.svg$/i.test(path) ? await svgAddress(b) : (obj = URL.createObjectURL(b));
      if (alive) setGot({ sid, path, src: address }); else if (obj) URL.revokeObjectURL(obj);
    }).catch(() => { /* its description stays */ });
    return () => { alive = false; if (obj) URL.revokeObjectURL(obj); };
  }, [sid, path, made]);
  const name = alt || path.split('/').pop() || path;
  // eslint-disable-next-line @next/next/no-img-element -- read with the sign-in, its size known only then
  const shown = src ? <img className="reply-pic" src={src} alt={name} onError={() => setGot({ sid, path, src: '' })} /> : <>{name}</>;
  return onOpen ? <button type="button" className="reply-pic-open" aria-label={`Open ${name}`} onClick={onOpen}>{shown}</button> : shown;
}
