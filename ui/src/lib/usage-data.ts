'use client';
// Usage data, the console's half (docs/usage-data.md): how often each page, main action and flow step was used, as counts by a
// listed name. They are added up in this tab's memory and handed to this instance's own server about once a minute
// and when the page is left. Nothing is counted before the notice was answered or while usage data is off, nothing is
// stored in the browser, and a report that fails is dropped without a word.
import { useEffect, useState } from 'react';

export type Page = 'start' | 'studio' | 'new_harness' | 'harness' | 'shop' | 'kit' | 'extensions' | 'memories' | 'memory'
  | 'providers' | 'api_keys' | 'settings' | 'letter' | 'other';
export type Action = 'create_harness' | 'duplicate_harness' | 'run_task' | 'stop_task' | 'answer_question' | 'start_kit'
  | 'connect_provider' | 'add_plugin' | 'add_tool_server' | 'add_skill' | 'create_memory' | 'create_api_key'
  | 'copy_agents_guide' | 'share_task' | 'start_voice_call' | 'upload_to_cloud';
export const FLOWS = {
  first_setup: ['console_opened', 'provider_connected', 'harness_created'],     // its last two steps are counted by the server
  new_harness: ['page_opened', 'build_started', 'saved'],
  starter_kit: ['kit_opened', 'start_pressed', 'set_up'],
  connect_provider: ['form_opened', 'key_submitted', 'key_accepted'],
  build_api: ['keys_page_opened', 'key_created'],                               // and this one's last
} as const;
export type Flow = keyof typeof FLOWS;

export interface UsageView {
  state: 'ask' | 'on' | 'off';
  /** the environment variable that decides, or '' when the switch does */
  controlled_by: string;
  preview: boolean;
  install_id: string;
  next: Record<string, unknown>;
  last: { at: number; summary: Record<string, unknown> } | null;
}

const URL_ = '/api/harness/v1/usage-data';
const EVERY_MS = 60_000;
const MAX = 200;                       // what one report may say of one name

let on = false;
let view: UsageView | null = null;
let page: Page | null = null;
let steps: Record<string, Record<string, number>> = {};
let actions: Record<string, number> = {};
let flows: Record<string, Record<string, number>> = {};
const at: Partial<Record<Flow, number>> = {};
const subs = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | null = null;

const add = (to: Record<string, number>, k: string) => { to[k] = Math.min(MAX, (to[k] || 0) + 1); };
function clear() { steps = {}; actions = {}; flows = {}; }

/** Which listed page an address is. The address itself is never kept or sent. */
export function pageOf(path: string): Page {
  const p = path.replace(/\/+$/, '') || '/';
  if (p === '/studio/new') return 'new_harness';
  if (/^\/studio\/[^/]+$/.test(p)) return 'harness';
  if (/^\/shop\/[^/]+$/.test(p)) return 'kit';
  if (/^\/memories\/[^/]+$/.test(p)) return 'memory';
  const known: Record<string, Page> = { '/start': 'start', '/studio': 'studio', '/shop': 'shop', '/extensions': 'extensions',
    '/memories': 'memories', '/byok': 'providers', '/keys': 'api_keys', '/profile': 'settings', '/settings': 'settings', '/letter': 'letter' };
  return known[p] || 'other';
}

export function countAction(a: Action): void { if (on) add(actions, a); }

/** A step of a flow was reached. A step counts once each time the flow is gone through: the first step begins it
 *  again, and going back to an earlier one counts nothing. */
export function countStep<F extends Flow>(f: F, step: (typeof FLOWS)[F][number]): void {
  if (!on) return;
  const i = (FLOWS[f] as readonly string[]).indexOf(step);
  const was = at[f] ?? -1;
  if (i !== 0 && i <= was) return;
  at[f] = i;
  add(flows[f] ||= {}, step);
}

export function countPage(path: string): void {
  const next = pageOf(path);
  const from = page;
  page = next;
  if (!on || from === next) return;
  if (from) add(steps[from] ||= {}, next);
  if (next === 'kit') countStep('starter_kit', 'kit_opened');
  if (next === 'api_keys') countStep('build_api', 'keys_page_opened');
}

/** Hands what was counted to this instance's server. */
export function report(): void {
  if (!on || !(Object.keys(steps).length + Object.keys(actions).length + Object.keys(flows).length)) return;
  const body = JSON.stringify({ page_steps: steps, actions, flows });
  clear();
  void fetch(`${URL_}/counts`, { method: 'POST', headers: { 'content-type': 'application/json' }, body, keepalive: true }).catch(() => {});
}

function take(v: UsageView): UsageView {
  const starts = v.state === 'on' && !on;
  view = v;
  on = v.state === 'on';
  if (!on) { clear(); (Object.keys(at) as Flow[]).forEach((k) => delete at[k]); }
  if (starts) countStep('first_setup', 'console_opened');
  if (on && !timer && typeof window !== 'undefined') {
    timer = setInterval(report, EVERY_MS);
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') report(); });
  }
  subs.forEach((f) => f());
  return v;
}

export async function readUsage(): Promise<UsageView> {
  const r = await fetch(URL_, { cache: 'no-store' });
  if (!r.ok) throw new Error(String(r.status));
  return take(await r.json() as UsageView);
}

/** The admin's answer. Throws when it was not kept. Off stops the counting here before the server is asked. */
export async function answerUsage(want: boolean): Promise<UsageView> {
  if (!want) { on = false; clear(); }
  const r = await fetch(URL_, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ on: want }) });
  if (!r.ok) throw new Error(String(r.status));
  return take(await r.json() as UsageView);
}

/** The state as this tab last read it, read once per load; null until it was read (and when it could not be). */
export function useUsage(): UsageView | null {
  const [v, setV] = useState(view);
  useEffect(() => {
    const f = () => setV(view);
    subs.add(f);
    if (view) f(); else void readUsage().catch(() => {});
    return () => { subs.delete(f); };
  }, []);
  return v;
}
