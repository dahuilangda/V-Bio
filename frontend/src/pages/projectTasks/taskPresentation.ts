import type { ProjectTask } from '../../types/models';
import { isPredictionLikeWorkflowKey, normalizeWorkflowKey, type WorkflowKey } from '../../utils/workflows';
import { toneForIptm, toneForPae, toneForPlddt, toneForProbability, type MetricTone } from '../../utils/metricTone';

export { backendLabel } from '../../config/engineCapabilities';
export { toneForIptm, toneForPae, toneForPlddt, toneForProbability };
export type { MetricTone };

export const TASK_STATE_FILTER_OPTIONS = ['all', 'DRAFT', 'QUEUED', 'RUNNING', 'SUCCESS', 'FAILURE', 'REVOKED'] as const;

function hasObjectFields(value: unknown): boolean {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value as Record<string, unknown>).length > 0);
}

function toSearchText(task: ProjectTask): string {
  return [task.name, task.summary, task.status_text, task.error_text].join(' ').toLowerCase();
}

function includesAny(text: string, tokens: string[]): boolean {
  return tokens.some((token) => text.includes(token));
}

export function formatMetric(value: number | null, fractionDigits: number): string {
  if (value === null) return '-';
  return value.toFixed(fractionDigits);
}

export function taskStateLabel(state: ProjectTask['task_state']): string {
  if (state === 'QUEUED') return 'Queued';
  if (state === 'RUNNING') return 'Running';
  if (state === 'SUCCESS') return 'Completed';
  if (state === 'FAILURE') return 'Failed';
  if (state === 'REVOKED') return 'Cancelled';
  return 'Draft';
}

export function taskStateTone(state: ProjectTask['task_state']): 'draft' | 'queued' | 'running' | 'success' | 'failure' | 'revoked' {
  if (state === 'QUEUED') return 'queued';
  if (state === 'RUNNING') return 'running';
  if (state === 'SUCCESS') return 'success';
  if (state === 'FAILURE') return 'failure';
  if (state === 'REVOKED') return 'revoked';
  return 'draft';
}

function normalizeStatusToken(value: string): string {
  return value.trim().toLowerCase().replace(/[_\s-]+/g, '');
}

export function shouldShowRunNote(state: ProjectTask['task_state'], note: string): boolean {
  const trimmed = note.trim();
  if (!trimmed) return false;
  const normalizedNote = normalizeStatusToken(trimmed);
  const normalizedState = normalizeStatusToken(state);
  if (normalizedNote === normalizedState) return false;
  const label = taskStateLabel(state);
  if (normalizedNote === normalizeStatusToken(label)) return false;
  if (
    normalizedState === 'success' &&
    (/completed successfully|succeeded/i.test(trimmed) || /^(task\s+)?finished\.?$/i.test(trimmed))
  ) {
    return false;
  }
  if (normalizedState === 'revoked' && normalizedNote === 'canceled') return false;
  return true;
}

export function resolveTaskWorkflowKey(task: ProjectTask, fallbackTaskType: string): WorkflowKey {
  const confidence = hasObjectFields(task.confidence) ? task.confidence as Record<string, unknown> : {};
  const affinity = hasObjectFields(task.affinity) ? task.affinity as Record<string, unknown> : {};
  const normalizedBackend = String(task.backend || confidence.backend || affinity.backend || '').trim().toLowerCase();
  if (normalizedBackend === 'nesso' || normalizedBackend === 'nesso1' || normalizedBackend === 'nesso-1') {
    return 'virtual_screening';
  }
  const normalizedFallback = normalizeWorkflowKey(fallbackTaskType);
  if (isPredictionLikeWorkflowKey(normalizedFallback) || normalizedFallback === 'affinity' || normalizedFallback === 'lead_optimization') {
    return normalizedFallback;
  }

  const searchText = toSearchText(task);
  if (includesAny(searchText, ['lead optimization', 'lead-opt', 'lead_opt', 'mmp', 'fragment'])) {
    return 'lead_optimization';
  }
  if (includesAny(searchText, ['affinity', 'binding', 'pocket score', 'delta g', 'ic50'])) {
    return 'affinity';
  }

  if (hasObjectFields(task.affinity)) {
    const affinityPayload = task.affinity as Record<string, unknown>;
    if (
      typeof affinityPayload.binding_probability === 'number' ||
      typeof affinityPayload.predicted_affinity === 'number' ||
      typeof affinityPayload.affinity_score === 'number'
    ) {
      return 'affinity';
    }
  }

  return 'prediction';
}
