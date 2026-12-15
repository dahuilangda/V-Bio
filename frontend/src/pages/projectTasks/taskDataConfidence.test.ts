import { describe, expect, it } from 'vitest';
import type { ProjectTask } from '../../types/models';
import { readTaskConfidenceMetrics } from './taskDataConfidence';
import type { TaskMetricContext } from './taskListTypes';

function taskWith(confidence: Record<string, unknown>): ProjectTask {
  return {
    id: 'row-1',
    task_id: 'cel-1',
    project_id: 'p-1',
    name: 'prediction task',
    task_state: 'SUCCESS',
    backend: 'boltz',
    confidence
  } as unknown as ProjectTask;
}

const PAIR: TaskMetricContext = { targetChainId: 'A', ligandChainId: 'B', chainIds: ['A', 'B'], strictPairIptm: true };

describe('task list ipTM', () => {
  it('is the ipTM of the target and ligand chains when the row carries the chain-pair matrix', () => {
    const metrics = readTaskConfidenceMetrics(
      taskWith({ iptm: 0.55, chain_ids: ['A', 'B'], chain_pair_iptm: [[0.77, 0.54], [0.55, 0.8]] }),
      PAIR
    );
    expect(metrics.iptm).toBe(0.55);
  });

  it('stays empty when only a complex-wide ipTM is stored', () => {
    expect(readTaskConfidenceMetrics(taskWith({ iptm: 0.55 }), PAIR).iptm).toBeNull();
  });
});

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
