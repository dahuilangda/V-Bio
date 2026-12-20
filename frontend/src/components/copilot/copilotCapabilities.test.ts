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
  const labels = (state: string) => copilotCapabilityChips('task_detail', {
    page: { workflowKey: 'peptide_design' }, runtime: { authoritativeTaskState: state }
  }, CAPABILITIES).map((item) => item.label);

  it('limits suggestions to available page skills', () => {
    expect(copilotCapabilityChips('project_list', {}, CAPABILITIES).map((item) => item.label))
      .toEqual(['Review projects', 'Find a project']);
    expect(copilotCapabilityChips('task_list', {}, [])).toEqual([]);
    expect(copilotCapabilityChips('task_list', {}, CAPABILITIES)).toHaveLength(3);
  });

  it('matches the current run state', () => {
    expect(labels('DRAFT')).toEqual(['Check inputs', 'Review settings']);
    expect(labels('STARTED')).toEqual(['Check progress']);
    expect(labels('FAILURE')).toEqual(['Diagnose failure', 'Review settings']);
    expect(labels('SUCCESS')).toEqual(['Review results', 'Review settings']);
  });
});
