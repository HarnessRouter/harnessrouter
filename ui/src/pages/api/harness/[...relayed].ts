// /api/harness/*: the relay to the gateway, as app/api/harness/[...path]/proxy.ts does it. It is mounted here and not
// in app/ because files go through it: only here can a body be read at the pace the gateway takes it (lib/raw-relay.ts).
// The segment's name is one no caller uses: Next takes a query parameter of the same name for the segment's and drops it.
import type { NextApiRequest, NextApiResponse } from 'next';
import * as relay from '@/app/api/harness/[...path]/proxy';
import { answer, requestOf } from '@/lib/raw-relay';

export const config = { api: { bodyParser: false, responseLimit: false, externalResolver: true } };

const METHODS = { GET: relay.GET, HEAD: relay.GET, POST: relay.POST, PUT: relay.PUT, PATCH: relay.PATCH, DELETE: relay.DELETE, OPTIONS: relay.OPTIONS };

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  const run = METHODS[req.method as keyof typeof METHODS];
  if (!run) { res.statusCode = 405; res.end(); return; }
  const path = ([] as string[]).concat(req.query.relayed ?? []);
  await answer(req, res, await run(requestOf(req, res), { params: Promise.resolve({ path }) }));
}
