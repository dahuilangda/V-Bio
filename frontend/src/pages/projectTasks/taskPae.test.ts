import { describe, expect, it } from 'vitest';
import type { ProjectTask } from '../../types/models';
import { readTaskConfidenceMetrics } from './taskDataConfidence';

function taskWith(confidence: Record<string, unknown>): ProjectTask {
  return {
    id: 'row-1',
    task_id: 'cel-1',
    project_id: 'p-1',
    name: 'prediction task',
    task_state: 'SUCCESS',
    backend: 'esmfold2',
    confidence
  } as unknown as ProjectTask;
}

describe('task list PAE', () => {
  it('shows the token-pair PAE mean rather than another error scalar', () => {
    const metrics = readTaskConfidenceMetrics(taskWith({ pae: 6.86, complex_pde: 1.41, gpde: 0.71 }));
    expect(metrics.pae).toBe(6.86);
  });

  it('keeps reading the stored scalars of rows that predate the PAE key', () => {
    expect(readTaskConfidenceMetrics(taskWith({ complex_pde: 1.41 })).pae).toBe(1.41);
    expect(readTaskConfidenceMetrics(taskWith({ gpde: 0.71 })).pae).toBe(0.71);
    expect(readTaskConfidenceMetrics(taskWith({ iptm: 0.7 })).pae).toBeNull();
  });
});
