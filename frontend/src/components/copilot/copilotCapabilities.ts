import type { CopilotCapabilityHint } from '../../api/copilotApi';
import type { CopilotContextType } from '../../types/models';

export interface CopilotCapabilityChip {
  label: string;
  prompt: string;
}

type Suggestion = [skill: string, label: string, prompt: string];

const lists: Record<'project_list' | 'task_list', Suggestion[]> = {
  project_list: [
    ['project_list_analysis', 'Review projects', 'Summarize activity across my visible projects.'],
    ['project_list_filter_sort', 'Find a project', 'Filter projects by ']
  ],
  task_list: [
    ['task_list_analysis', 'Review tasks', 'Which tasks need attention?'],
    ['task_list_filter_sort', 'Filter tasks', 'Show tasks that '],
    ['task_creation_planning', 'Plan a task', 'Help me set up a task for ']
  ]
};

const workflowLabels: Record<string, string> = {
  prediction: 'prediction',
  virtual_screening: 'screening',
  affinity: 'docking',
  peptide_design: 'peptide design',
  lead_optimization: 'lead optimization'
};

function detailSuggestions(payload: Record<string, unknown>): Suggestion[] {
  const page = payload.page as Record<string, unknown> | undefined;
  const runtime = payload.runtime as Record<string, unknown> | undefined;
  const workflow = String(page?.workflowKey || '');
  const state = String(runtime?.authoritativeTaskState || runtime?.displayTaskState || '').toLowerCase();
  if (['running', 'queued', 'pending', 'started', 'progress', 'retry'].includes(state)) {
    return [['collaboration_message', 'Check progress', 'What is the current status of this run?']];
  }
  const items: Suggestion[] = [];
  if (['success', 'completed', 'succeeded'].includes(state)) {
    items.push(['task_result_analysis', 'Review results', 'Summarize the main findings and limitations of this run.']);
  } else if (['failed', 'failure', 'error'].includes(state)) {
    items.push(['collaboration_message', 'Diagnose failure', 'Why did this run fail? Check the error and suggest a fix.']);
  } else {
    items.push(['collaboration_message', 'Check inputs', 'Check this draft for missing or incompatible inputs.']);
  }
  const label = workflowLabels[workflow];
  if (label) items.push([`${workflow}.submit_plan`, 'Review settings', `Review the ${label} settings for this task.`]);
  return items;
}

export function copilotCapabilityChips(
  contextType: CopilotContextType,
  contextPayload: Record<string, unknown>,
  capabilities: CopilotCapabilityHint[]
): CopilotCapabilityChip[] {
  const available = new Set(capabilities.map((item) => item.name));
  const suggestions = contextType === 'task_detail' ? detailSuggestions(contextPayload) : lists[contextType];
  return suggestions.filter(([skill]) => available.has(skill)).map(([, label, prompt]) => ({ label, prompt }));
}
