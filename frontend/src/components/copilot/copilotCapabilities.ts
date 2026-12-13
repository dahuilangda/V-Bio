import type { CopilotCapabilityHint } from '../../api/copilotApi';
import type { CopilotContextType } from '../../types/models';

export interface CopilotCapabilityChip {
  label: string;
  summary: string;
}

interface CapabilityPresentation {
  label: string;
  contexts: CopilotContextType[];
  workflow?: string;
}

const CAPABILITIES: Record<string, CapabilityPresentation> = {
  collaboration_message: { label: 'Discuss · interpret · summarize', contexts: ['project_list', 'task_list', 'task_detail'] },
  project_list_analysis: { label: 'Project stats', contexts: ['project_list'] },
  project_list_filter_sort: { label: 'Filter projects', contexts: ['project_list'] },
  task_list_analysis: { label: 'Task insights', contexts: ['task_list'] },
  task_list_filter_sort: { label: 'Filter tasks', contexts: ['task_list'] },
  task_result_analysis: { label: 'Interpret results', contexts: ['task_list', 'task_detail'] },
  task_creation_planning: { label: 'Plan a task', contexts: ['task_list'] },
  task_submission_planning: { label: 'Rerun & submit', contexts: ['task_list', 'task_detail'] },
  'prediction.submit_plan': { label: 'Rerun prediction', contexts: ['task_detail'], workflow: 'prediction' },
  'virtual_screening.submit_plan': { label: 'Rerun screening', contexts: ['task_detail'], workflow: 'virtual_screening' },
  'affinity.submit_plan': { label: 'Run docking', contexts: ['task_detail'], workflow: 'affinity' },
  'peptide_design.submit_plan': { label: 'Peptide design settings', contexts: ['task_detail'], workflow: 'peptide_design' },
  'lead_optimization.submit_plan': { label: 'Lead optimization', contexts: ['task_detail'], workflow: 'lead_optimization' }
};

function currentWorkflow(contextPayload: Record<string, unknown>): string {
  const page = contextPayload.page;
  if (!page || typeof page !== 'object') return '';
  return String((page as Record<string, unknown>).workflowKey || '').trim();
}

export function copilotCapabilityChips(
  contextType: CopilotContextType,
  contextPayload: Record<string, unknown>,
  capabilities: CopilotCapabilityHint[]
): CopilotCapabilityChip[] {
  const workflow = currentWorkflow(contextPayload);
  return Object.entries(CAPABILITIES).flatMap(([name, presentation]) => {
    const hint = capabilities.find((item) => item.name === name);
    if (!hint || !presentation.contexts.includes(contextType)) return [];
    if (presentation.workflow && presentation.workflow !== workflow) return [];
    return [{ label: presentation.label, summary: hint.summary }];
  });
}
