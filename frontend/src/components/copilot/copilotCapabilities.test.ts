import { describe, expect, it } from 'vitest';
import type { CopilotCapabilityHint } from '../../api/copilotApi';
import { copilotCapabilityChips } from './copilotCapabilities';

const NAMES = [
  'collaboration_message', 'project_list_analysis', 'project_list_filter_sort', 'task_list_analysis',
  'task_list_filter_sort', 'task_result_analysis', 'task_creation_planning', 'task_submission_planning',
  'prediction.submit_plan', 'virtual_screening.submit_plan', 'affinity.submit_plan', 'peptide_design.submit_plan',
  'lead_optimization.submit_plan'
];
const CAPABILITIES: CopilotCapabilityHint[] = NAMES.map((name) => ({ name, short: '中文', summary: `About ${name}` }));

describe('copilotCapabilityChips', () => {
  it('shows list capabilities on the project list and nothing from task pages', () => {
    expect(copilotCapabilityChips('project_list', {}, CAPABILITIES).map((chip) => chip.label))
      .toEqual(['Discuss · interpret · summarize', 'Project stats', 'Filter projects']);
  });

  it('shows task list capabilities without workflow-specific ones', () => {
    expect(copilotCapabilityChips('task_list', {}, CAPABILITIES).map((chip) => chip.label))
      .toEqual(['Discuss · interpret · summarize', 'Task insights', 'Filter tasks', 'Interpret results', 'Plan a task', 'Rerun & submit']);
  });

  it('adds only the current workflow capability on a task page', () => {
    const payload = { page: { workflowKey: 'affinity' } };
    expect(copilotCapabilityChips('task_detail', payload, CAPABILITIES).map((chip) => chip.label))
      .toEqual(['Discuss · interpret · summarize', 'Interpret results', 'Rerun & submit', 'Run docking']);
  });

  it('takes labels from the frontend and tooltips from the server', () => {
    expect(copilotCapabilityChips('project_list', {}, CAPABILITIES)[1]).toEqual({ label: 'Project stats', summary: 'About project_list_analysis' });
    expect(copilotCapabilityChips('task_list', {}, [])).toEqual([]);
  });
});
