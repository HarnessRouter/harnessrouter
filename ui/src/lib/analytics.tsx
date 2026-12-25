'use client';
// The console's call sites, shared with the hosted console. In this edition an event becomes a count by a listed name
// (lib/usage-data.ts) and nothing more: what the call carries beside its name is not read, except whether a harness
// came from New harness. An event that is not listed here counts nothing.
import { countAction, countStep } from './usage-data';

export function track(event: string, props?: Record<string, unknown>): void {
  switch (event) {
    case 'harness_created':
      countAction('create_harness');
      countStep('first_setup', 'harness_created');
      if (props?.surface === 'new_setup') countStep('new_harness', 'saved');
      break;
    case 'task_started': countAction('run_task'); break;
    case 'byok_key_added':
      countAction('connect_provider');
      countStep('connect_provider', 'key_accepted');
      countStep('first_setup', 'provider_connected');
      break;
    case 'api_key_created': countAction('create_api_key'); countStep('build_api', 'key_created'); break;
    case 'agents_guide_copied': countAction('copy_agents_guide'); break;
  }
}
