import { describe, expect, it } from 'vitest';
import { peptideEffectiveLength, handleRuntimePeptideNonNaturalRangeChangeAction } from './editorActions';
import { mergeTaskInputOptionsIntoProperties, readTaskInputOptions } from './projectTaskSnapshot';
import { normalizeProjectInputConfig, normalizeInputComponents } from '../../utils/projectInputs';
import type { ProjectInputConfig, ProjectTask } from '../../types/models';

function config(options: Record<string, unknown>, components: ProjectInputConfig['components'] = []): ProjectInputConfig {
  return { version: 1, components, constraints: [], properties: { affinity: false }, options: { seed: 42, ...options } } as unknown as ProjectInputConfig;
}

describe('peptide design options', () => {
  it('survive the normalization a submission goes through', () => {
    const normalized = normalizeProjectInputConfig(config({
      peptideProposerBackend: 'rfd4', peptideScorerBackend: 'alphafold3', rfd4Spec: 'HELIX sheet', lowVram: true, affinityDockBlind: true
    }));
    expect(normalized.options).toMatchObject({
      peptideProposerBackend: 'rfd4', peptideScorerBackend: 'alphafold3', rfd4Spec: 'HELIX sheet', lowVram: true, affinityDockBlind: true
    });
    const absent = normalizeProjectInputConfig(config({ peptideProposerBackend: 'other', peptideScorerBackend: '  ' }));
    expect(absent.options.peptideProposerBackend).toBeUndefined();
    expect(absent.options.peptideScorerBackend).toBeUndefined();
    expect(absent.options.lowVram).toBeUndefined();
  });

  it('are stored with the task and read back', () => {
    const properties = mergeTaskInputOptionsIntoProperties(null, {
      seed: 7, peptideProposerBackend: 'rfd4', peptideScorerBackend: 'mol1', rfd4Spec: 'spec', affinityDockBlind: true
    });
    expect(readTaskInputOptions({ properties } as unknown as ProjectTask)).toMatchObject({
      seed: 7, peptideProposerBackend: 'rfd4', peptideScorerBackend: 'mol1', rfd4Spec: 'spec', affinityDockBlind: true
    });
  });

  it('take the open range maximum as the peptide length', () => {
    expect(peptideEffectiveLength({ peptideLengthMin: 12, peptideLengthMax: 30 })).toBe(30);
    expect(peptideEffectiveLength({ peptideBinderLength: 17 })).toBe(17);
    expect(peptideEffectiveLength({})).toBe(20);
    let next: Record<string, unknown> | undefined;
    const setDraft = ((update: (draft: unknown) => unknown) => {
      next = update({ inputConfig: { options: { peptideLengthMin: 12, peptideLengthMax: 30, peptideResiduePool: [{ kind: 'custom', code: 'NLE', smiles: 'C' }] } } }) as never;
    }) as never;
    handleRuntimePeptideNonNaturalRangeChangeAction({ min: 0, max: 28, setDraft });
    const options = ((next as unknown as { inputConfig: { options: Record<string, unknown> } }).inputConfig.options);
    expect(options.peptideNonNaturalMax).toBe(28);
  });
});

describe('protein MSA mode', () => {
  it('is kept when components are normalized', () => {
    const [protein, unsetting] = normalizeInputComponents([
      { id: 'A', type: 'protein', numCopies: 1, sequence: 'MKT', useMsa: true, msaMode: 'env' },
      { id: 'B', type: 'protein', numCopies: 1, sequence: 'MKT', useMsa: true } as never
    ]);
    expect(protein.msaMode).toBe('env');
    expect(unsetting.msaMode).toBeUndefined();
    expect(normalizeProjectInputConfig(config({}, [
      { id: 'A', type: 'protein', numCopies: 1, sequence: 'MKT', msaMode: 'env' }
    ])).components[0].msaMode).toBe('env');
  });
});
