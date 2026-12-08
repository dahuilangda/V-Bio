
import type { CopilotTraceStep, ProjectCopilotMessage } from '../../types/models';

export function readSessionId(message: ProjectCopilotMessage): string {
  const value = message.metadata?.session_id;
  const normalized = typeof value === 'string' ? value.trim() : '';
  return normalized || 'default';
}

export function readPlannerTrace(value: unknown): CopilotTraceStep[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is CopilotTraceStep => {
    if (!item || typeof item !== 'object') return false;
    const step = item as Record<string, unknown>;
    return typeof step.event === 'string' && step.event.trim() !== '' && Number.isInteger(Number(step.round));
  });
}

export function collectCopilotMemory(
  messages: ProjectCopilotMessage[],
  sessionId: string,
  cap = 20
): Record<string, unknown>[] {
  const LONG_FIELDS = new Set(['sequence', 'smiles']);
  const chronological: Record<string, unknown>[] = [];
  for (const message of messages) {
    if (readSessionId(message) !== sessionId || message.role !== 'assistant') continue;
    const observations = message.metadata?.planner_observations;
    if (!Array.isArray(observations)) continue;
    for (const record of observations) {
      if (record && typeof record === 'object' && !Array.isArray(record)) {
        const compact: Record<string, unknown> = {};
        for (const [key, val] of Object.entries(record as Record<string, unknown>)) {
          if (LONG_FIELDS.has(key) && typeof val === 'string' && val.length > 60) {
            continue;
          } else if (typeof val === 'string' && val.length > 80) {
            compact[key] = val.slice(0, 80);
          } else {
            compact[key] = val;
          }
        }
        chronological.push(compact);
      }
    }
  }
  return chronological.length > cap ? chronological.slice(chronological.length - cap) : chronological;
}

function skillLabel(skill: unknown): string {
  const name = String(skill || '').trim();
  if (!name) return '';
  const source = name.split('.')[0];
  if (!source) return name;
  return source.charAt(0).toUpperCase() + source.slice(1);
}

function observationQuery(observation: Record<string, unknown>): string {
  const items = Array.isArray(observation.items) ? observation.items : [];
  const first = items[0];
  if (!first || typeof first !== 'object') return '';
  const args = (first as Record<string, unknown>).arguments;
  if (!args || typeof args !== 'object') return '';
  const argMap = args as Record<string, unknown>;
  const query = String(argMap.query || argMap.identifier || argMap.accession || argMap.name || argMap.text || '').trim();
  return query ? `"${query}"` : '';
}

export function formatTraceStep(step: CopilotTraceStep): string {
  const detail = (step.detail && typeof step.detail === 'object' ? step.detail : {}) as Record<string, unknown>;
  switch (step.event) {
    case 'model_request': {
      const round = step.round;
      return round === 0 ? 'Understanding your request' : 'Refining the plan';
    }
    case 'malformed_output':
      return 'Reformatting response';
    case 'audit_rejected':
      return 'Adjusting approach';
    case 'terminal': {
      const state = String(detail.state || '');
      if (state === 'await_confirmation') return 'Ready for your confirmation';
      if (state === 'needs_input') return 'Waiting for your input';
      if (state === 'outline') return 'Plan outlined';
      if (state === 'failed') return 'Could not complete the plan';
      return 'Complete';
    }
    case 'progress_note':
      return String(detail.note || '').trim() || 'Working';
    case 'no_convergence':
      return 'Could not settle on a plan — the reply explains what broke';
    case 'outline': {
      const steps = Array.isArray(detail.steps) ? detail.steps.length : 0;
      return steps > 0 ? `Outlined ${steps}-step plan` : 'Planning';
    }
    case 'step_done': {
      const desc = String(detail.description || '').trim();
      if (desc) return `✓ ${desc}`;
      const materialized = Number(detail.materialized) || 0;
      if (materialized > 0) return `✓ Prepared ${materialized} action${materialized === 1 ? '' : 's'} from retrieved data`;
      return '✓ Step complete';
    }
    case 'writes_materialized': {
      const n = Number(detail.materialized) || 0;
      return `✓ Prepared ${n} action${n === 1 ? '' : 's'} from retrieved data`;
    }
    case 'skill_observations': {
      const observations = Array.isArray(detail.observations) ? detail.observations : [];
      const parts: string[] = [];
      let total = 0;
      for (const item of observations) {
        if (!item || typeof item !== 'object') continue;
        const observation = item as Record<string, unknown>;
        const source = skillLabel(observation.skill);
        const query = observationQuery(observation);
        if (observation.ok !== true) {
          parts.push(`${source} unavailable${query ? ` (${query})` : ''}`);
          continue;
        }
        const success = Number(observation.successCount);
        const count = Number(observation.count);
        const n = Number.isInteger(success) ? success : Number.isInteger(count) ? count : 0;
        total += n;
        const label = n > 0 ? `${source}: ${n} result${n === 1 ? '' : 's'}` : `${source}: no match`;
        parts.push(query ? `${label} for ${query}` : label);
      }
      if (parts.length === 0) return 'No results found';
      return parts.join('; ');
    }
    default:
      return step.event;
  }
}

export interface CopilotPlanProgress {
  steps: string[];
  current: number;
}

export function readPlanProgress(steps: CopilotTraceStep[]): CopilotPlanProgress | null {
  let base: { steps: string[]; current: number } | null = null;
  for (const step of steps) {
    const detail = (step.detail && typeof step.detail === 'object' ? step.detail : {}) as Record<string, unknown>;
    if (step.event === 'outline' && Array.isArray(detail.steps)) {
      base = { steps: detail.steps.map((item) => String(item || '').trim()).filter(Boolean), current: 0 };
      continue;
    }
    if (!base) continue;
    if (step.event === 'step_done') {
      const oneBased = Number(detail.step);
      base = { steps: base.steps, current: Number.isInteger(oneBased) && oneBased > 0 ? oneBased : base.current + 1 };
    }
  }
  if (!base || base.steps.length < 2) return null;
  return base;
}

export function readPlan(value: unknown): CopilotPlanProgress | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const steps = Array.isArray(raw.steps) ? raw.steps.map((item) => String(item || '').trim()).filter(Boolean) : [];
  if (steps.length < 2) return null;
  const current = Number(raw.current);
  return { steps, current: Number.isInteger(current) ? Math.min(Math.max(0, current), steps.length) : 0 };
}


export type CopilotActionResolutionStatus = 'applied' | 'cancelled' | 'failed';

export interface CopilotActionResolution {
  plan_id: string;
  operation_id: string;
  status: CopilotActionResolutionStatus;
  skill?: string;
  label?: string;
  detail?: string;
  error?: string;
  arguments?: Record<string, unknown>;
}

export function readActionResolutions(message: ProjectCopilotMessage): CopilotActionResolution[] {
  const value = message.metadata?.action_resolutions;
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!item || typeof item !== 'object') return [];
    const resolution = item as Partial<CopilotActionResolution>;
    const planId = String(resolution.plan_id || '').trim();
    const operationId = String(resolution.operation_id || '').trim();
    const status = resolution.status;
    if (!planId || !operationId || (status !== 'applied' && status !== 'cancelled' && status !== 'failed')) return [];
    return [{
      plan_id: planId,
      operation_id: operationId,
      status,
      ...(typeof resolution.skill === 'string' && resolution.skill ? { skill: resolution.skill } : {}),
      ...(typeof resolution.label === 'string' && resolution.label ? { label: resolution.label } : {}),
      ...(typeof resolution.detail === 'string' && resolution.detail ? { detail: resolution.detail } : {}),
      ...(typeof resolution.error === 'string' && resolution.error ? { error: resolution.error } : {}),
      ...(resolution.arguments && typeof resolution.arguments === 'object' && !Array.isArray(resolution.arguments)
        ? { arguments: resolution.arguments as Record<string, unknown> }
        : {}),
    }];
  });
}
