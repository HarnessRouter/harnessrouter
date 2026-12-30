// The version this instance runs and the latest released one, for the account menu and the upgrade notice. The repository's
// Latest release is the version the image tag `latest` serves. Asked server-side, so the browser never talks to GitHub, and nothing about
// this instance is sent. An answer is kept for six hours and a failed read for ten minutes. When GitHub does not
// answer, or this build is not a released version, there is no latest version to name.
import { NextResponse } from 'next/server';

const LATEST = 'https://api.github.com/repos/HarnessRouter/harnessrouter/releases/latest';
const KEEP_MS = 6 * 60 * 60 * 1000;
const RETRY_MS = 10 * 60 * 1000;
let known: { latest: string | null; until: number } | null = null;

export const dynamic = 'force-dynamic';

/** "0.47.12" or "v0.47.12" as numbers; anything else ("dev", a release candidate) is not a released version. */
function released(v: unknown): number[] | null {
  const m = /^v?(\d+)\.(\d+)\.(\d+)$/.exec(typeof v === 'string' ? v.trim() : '');
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function newer(a: number[], b: number[]): boolean {
  const i = a.findIndex((n, k) => n !== b[k]);
  return i >= 0 && a[i] > b[i];
}

async function readLatest(): Promise<string | null> {
  try {
    const r = await fetch(LATEST, {
      headers: { accept: 'application/vnd.github+json', 'user-agent': 'harnessrouter-console' },
      cache: 'no-store',
      signal: AbortSignal.timeout(5000),
    });
    return r.ok ? released((await r.json())?.tag_name)?.join('.') ?? null : null;
  } catch {
    return null;
  }
}

export async function GET() {
  const current = process.env.HR_VERSION || 'dev';
  const mine = released(current);
  if (!mine) return NextResponse.json({ current, latest: null, newer: false });
  if (!known || Date.now() >= known.until) {
    const latest = await readLatest();
    known = { latest, until: Date.now() + (latest ? KEEP_MS : RETRY_MS) };
  }
  const theirs = released(known.latest);
  return NextResponse.json({ current, latest: known.latest, newer: !!theirs && newer(theirs, mine) });
}
