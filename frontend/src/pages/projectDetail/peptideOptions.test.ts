import { selectedCustomResidueDefinitions } from './peptideCustomResidues';
import { describe, expect, it } from 'vitest';
import {
  peptideEffectiveLength,
  handleRuntimePeptideChiralityChangeAction,
  handleRuntimePeptideDesignModeChangeAction,
  handleRuntimePeptideNonNaturalRangeChangeAction,
  handleRuntimePeptideOralDeliveryChangeAction,
  handleRuntimePeptideProposerBackendChangeAction,
  handleRuntimePeptideSolubilityChangeAction
} from './editorActions';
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

  it('carry oral delivery and keep its length window inside the profile', () => {
    const normalized = normalizeProjectInputConfig(config({
      peptideOralDelivery: 'true', peptideLengthMin: 8, peptideLengthMax: 25
    }));
    expect(normalized.options).toMatchObject({ peptideOralDelivery: true, peptideLengthMin: 8, peptideLengthMax: 12 });
    expect(normalizeProjectInputConfig(config({ peptideLengthMin: 8, peptideLengthMax: 25 })).options).toMatchObject({
      peptideLengthMax: 25
    });
    expect(normalizeProjectInputConfig(config({
      peptideOralDelivery: true, peptideDesignMode: 'bicyclic', peptideLengthMin: 6, peptideLengthMax: 9
    })).options).toMatchObject({ peptideLengthMin: 8, peptideLengthMax: 9 });
    const properties = mergeTaskInputOptionsIntoProperties(null, { peptideOralDelivery: true });
    expect(readTaskInputOptions({ properties } as unknown as ProjectTask)).toMatchObject({ peptideOralDelivery: true });
  });

  it('turn oral delivery into a macrocycle, keep bicyclic, and drop it for linear or D-peptides', () => {
    const apply = (action: (params: { setDraft: never }) => void, options: Record<string, unknown>) => {
      let next: unknown;
      const setDraft = ((update: (draft: unknown) => unknown) => {
        next = update({ inputConfig: { options } });
      }) as never;
      action({ setDraft });
      return (next as { inputConfig: { options: Record<string, unknown> } }).inputConfig.options;
    };
    const soluble = apply(
      (params) => handleRuntimePeptideSolubilityChangeAction({ peptideSolubility: true, ...params }),
      { peptideDesignMode: 'linear', peptideOralDelivery: false }
    );
    const normalized = normalizeProjectInputConfig(config(soluble)).options;
    expect(normalized).toMatchObject({ peptideSolubility: true, peptideOralDelivery: false, peptideDesignMode: 'cyclic' });
    const properties = mergeTaskInputOptionsIntoProperties(null, normalized);
    expect(readTaskInputOptions({ properties } as unknown as ProjectTask)).toMatchObject({ peptideSolubility: true });
    const enabled = apply(
      (params) => handleRuntimePeptideOralDeliveryChangeAction({ peptideOralDelivery: true, ...params }),
      { peptideDesignMode: 'linear', peptideChirality: 'd', peptideLengthMin: 8, peptideLengthMax: 25 }
    );
    expect(enabled).toMatchObject({
      peptideOralDelivery: true, peptideDesignMode: 'cyclic', peptideChirality: 'l', peptideLengthMin: 8, peptideLengthMax: 12
    });
    expect(apply(
      (params) => handleRuntimePeptideOralDeliveryChangeAction({ peptideOralDelivery: true, ...params }),
      { peptideFixedModifications: [{ position: 1, ccd: 'NLE' }] }
    )).toMatchObject({
      peptideOralDelivery: true, peptideDesignMode: 'cyclic', peptideLengthMin: 6, peptideLengthMax: 12,
      peptideFixedModifications: [{ position: 1, ccd: 'NLE' }]
    });
    expect(apply(
      (params) => handleRuntimePeptideOralDeliveryChangeAction({ peptideOralDelivery: true, ...params }),
      { peptideDesignMode: 'bicyclic', peptideLengthMin: 15, peptideLengthMax: 15 }
    )).toMatchObject({
      peptideOralDelivery: true, peptideDesignMode: 'bicyclic', peptideLengthMin: 8, peptideLengthMax: 12
    });
    expect(apply(
      (params) => handleRuntimePeptideOralDeliveryChangeAction({ peptideOralDelivery: true, ...params }),
      { peptideUseInitialSequence: true, peptideInitialSequence: 'A'.repeat(20), peptideSequenceMask: 'X'.repeat(20) }
    )).toMatchObject({
      peptideOralDelivery: true, peptideInitialSequence: 'A'.repeat(12), peptideSequenceMask: 'X'.repeat(12)
    });
    expect(apply(
      (params) => handleRuntimePeptideDesignModeChangeAction({ peptideDesignMode: 'linear', ...params }),
      { peptideOralDelivery: true }
    )).toMatchObject({ peptideOralDelivery: false, peptideDesignMode: 'linear' });
    expect(apply(
      (params) => handleRuntimePeptideDesignModeChangeAction({ peptideDesignMode: 'bicyclic', ...params }),
      { peptideOralDelivery: true, peptideLengthMin: 6, peptideLengthMax: 12 }
    )).toMatchObject({
      peptideOralDelivery: true, peptideDesignMode: 'bicyclic', peptideLengthMin: 8, peptideLengthMax: 12
    });
    expect(apply(
      (params) => handleRuntimePeptideDesignModeChangeAction({ peptideDesignMode: 'cyclic', ...params }),
      { peptideOralDelivery: true, peptideDesignMode: 'bicyclic', peptideLengthMin: 8, peptideLengthMax: 12 }
    )).toMatchObject({ peptideOralDelivery: true, peptideDesignMode: 'cyclic' });
    expect(apply(
      (params) => handleRuntimePeptideChiralityChangeAction({ peptideChirality: 'd', ...params }),
      { peptideOralDelivery: true }
    )).toMatchObject({ peptideOralDelivery: false, peptideChirality: 'd' });
  });

  it('let a strategy that only ranks keep its proposals when a property objective is on', () => {
    const apply = (action: (params: { setDraft: never }) => void, options: Record<string, unknown>) => {
      let next: unknown;
      const setDraft = ((update: (draft: unknown) => unknown) => {
        next = update({ inputConfig: { options } });
      }) as never;
      action({ setDraft });
      return (next as { inputConfig: { options: Record<string, unknown> } }).inputConfig.options;
    };
    const rfd4 = { peptideProposerBackend: 'rfd4', peptideLengthMin: 16, peptideLengthMax: 16 };
    expect(apply(
      (params) => handleRuntimePeptideOralDeliveryChangeAction({ peptideOralDelivery: true, ...params }),
      { ...rfd4, peptideDesignMode: 'bicyclic' }
    )).toMatchObject({ peptideOralDelivery: true, peptideProposerBackend: 'rfd4', peptideLengthMin: 16, peptideLengthMax: 16 });
    expect(apply(
      (params) => handleRuntimePeptideSolubilityChangeAction({ peptideSolubility: true, ...params }),
      { ...rfd4, peptideDesignMode: 'cyclic' }
    )).toMatchObject({ peptideSolubility: true, peptideProposerBackend: 'rfd4', peptideDesignMode: 'cyclic' });
    expect(apply(
      (params) => handleRuntimePeptideProposerBackendChangeAction({ peptideProposerBackend: 'rfd4', ...params }),
      { peptideOralDelivery: true, peptideSolubility: true }
    )).toMatchObject({ peptideProposerBackend: 'rfd4', peptideOralDelivery: true, peptideSolubility: true });
    expect(normalizeProjectInputConfig(config({
      peptideOralDelivery: true, peptideProposerBackend: 'rfd4', peptideDesignMode: 'bicyclic',
      peptideLengthMin: 16, peptideLengthMax: 16
    })).options).toMatchObject({ peptideLengthMin: 16, peptideLengthMax: 16 });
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

it('keeps fixed structures across reloads without adding them to the sampling pool', () => {
  const custom = { ccd: 'U1234567', smiles: 'N[C@@H](CC)C(=O)O', backbone: { n: 0, ca: 1, c: 4, o: 5, oxt: 6 } };
  const { options } = normalizeProjectInputConfig(config({
    peptideFixedModifications: [2, 5].map((position) => ({ position, ccd: custom.ccd, custom }))
  }));
  expect(options.peptideResiduePool?.some((item) => item.code === custom.ccd)).toBeFalsy();
  expect(selectedCustomResidueDefinitions(options)).toEqual([custom]);
  expect(selectedCustomResidueDefinitions({ ...options, peptideFixedModifications: [] })).toEqual([]);
});
