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
