import { describe, expect, it } from 'vitest';
import type { ProjectTask } from '../../types/models';
import { withTaskMsaMode } from '../projectDetail/projectTaskSnapshot';
import { taskModeLabel } from './taskRuntimeUiUtils';

describe('task list mode', () => {
  it('names the MSA modes the way the input editor does', () => {
    expect(['none', 'auto', 'uniref', 'env', 'provided'].map(taskModeLabel)).toEqual([
      'None', 'Auto', 'UniRef', 'UniRef+Env', 'Input MSA'
    ]);
    expect(taskModeLabel('dock')).toBe('dock');
  });

  it('records the MSA mode next to the other task input options', () => {
    const properties = { affinity: false, target: null, ligand: null, binder: null } as unknown as ProjectTask['properties'];
    const withOptions = withTaskMsaMode(
      { ...properties, __vbio_input_options_v1: { seed: 7 } } as unknown as ProjectTask['properties'], 'provided'
    ) as unknown as Record<string, Record<string, unknown>>;
    expect(withOptions.__vbio_input_options_v1).toEqual({ seed: 7, msaMode: 'provided' });
    expect(withOptions.affinity).toBe(false);
    expect(withTaskMsaMode(properties, null)).toEqual(properties);
  });
});
