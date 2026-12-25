import { describe, expect, it } from 'vitest';
import {
  allowedConstraintTypesFor,
  ENGINES,
  engineCapability,
  engineOptionsFor,
  engineShapesDesignObjectives,
  engineSupportsFeature,
  peptideEngineOptionsFor
} from './engineCapabilities';
import type { DesignMode } from './engineCapabilities';

describe('engine capabilities', () => {
  it('offers only structure engines for prediction', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value).sort())
      .toEqual(['alphafold3', 'boltz', 'esmfold2', 'mol1', 'protenix', 'protenix2dock']);
  });

  it('keeps the design engine inside peptide design', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value)).not.toContain('rfd4');
    expect(ENGINES.rfd4.workflows).toEqual(['peptide_design']);
  });

  it('offers RFD4 as a design strategy in every design mode', () => {
    const modes: DesignMode[] = ['linear', 'cyclic', 'bicyclic'];
    expect(ENGINES.rfd4.design_modes).toEqual(modes);
    for (const designMode of modes) {
      expect(peptideEngineOptionsFor({ role: 'design', chirality: 'l', designMode }).map((option) => option.value))
        .toEqual(['esm3', 'rfd4']);
    }
    expect(peptideEngineOptionsFor({ role: 'design', chirality: 'd', designMode: 'linear' }).map((option) => option.value))
      .toEqual(['esm3']);
  });

  it('declares what each design mode needs and how objectives apply', () => {
    const declarations = (id: string) => ({
      requirements: ENGINES[id].design_requirements, objectives: ENGINES[id].design_objectives
    });
    expect(declarations('esm3')).toEqual({
      requirements: { bicyclic: ['seed', 'pocket', 'length_window'] }, objectives: 'shape'
    });
    expect(declarations('rfd4')).toEqual({
      requirements: {
        linear: ['target_structure'], cyclic: ['target_structure'],
        bicyclic: ['target_structure', 'seed', 'pocket', 'length_window']
      },
      objectives: 'rank'
    });
    expect(declarations('protenix2dock')).toEqual({ requirements: undefined, objectives: undefined });
    expect(Object.fromEntries(['esm3', 'rfd4', 'protenix2dock'].map((id) => [id, engineShapesDesignObjectives(id)])))
      .toEqual({ esm3: true, rfd4: false, protenix2dock: false });
  });

  it('declares template support per engine', () => {
    expect(Object.fromEntries(Object.keys(ENGINES).map((id) => [id, engineSupportsFeature(id, 'template')])))
      .toEqual({
        boltz: true, alphafold3: true, protenix: true, protenix2dock: true, mol1: true,
        esmfold2: false, esm3: false, rfd4: false, nesso: false, boltz2dock: true, mol1dock: true
      });
  });
});

  it('offers exactly the affinity-scoring engines for lead optimization', () => {
    expect(engineOptionsFor({ workflow: 'lead_optimization' }).map((option) => option.value).sort())
      .toEqual(['alphafold3', 'boltz', 'protenix', 'protenix2dock']);
  });

describe('workflow capabilities', () => {
  it('gives protenix2dock the protenix capabilities in every workflow', () => {
    expect(engineCapability('protenix2dock', 'prediction')).toBe(ENGINES.protenix2dock);
    expect(engineCapability('protenix2dock', 'peptide_design')).toBe(ENGINES.protenix2dock);
    expect(engineCapability('protenix2dock')?.features).toEqual(ENGINES.protenix.features);
    expect(engineCapability('protenix2dock')?.constraints).toEqual(ENGINES.protenix.constraints);
    expect(engineCapability('protenix', 'prediction')).toBe(ENGINES.protenix);
  });

  it('reads an engine narrowed for one workflow from its override', () => {
    const engine = ENGINES.mol1;
    const features = { ...engine.features };
    engine.workflow_overrides = { prediction: { features: { ...features, pocket: false } } };
    try {
      expect(engineSupportsFeature('mol1', 'pocket', 'prediction')).toBe(false);
      expect(engineSupportsFeature('mol1', 'pocket')).toBe(true);
      expect(engineSupportsFeature('mol1', 'msa', 'prediction')).toBe(features.msa);
      expect(engineCapability('mol1', 'peptide_design')).toBe(engine);
    } finally {
      delete engine.workflow_overrides;
    }
  });

  it('drives feature and constraint lookups by workflow', () => {
    expect(engineSupportsFeature('protenix2dock', 'pocket', 'prediction')).toBe(true);
    expect(engineSupportsFeature('protenix2dock', 'custom_ccd', 'prediction')).toBe(true);
    expect(engineSupportsFeature('mol1', 'affinity')).toBe(false);
    expect(engineSupportsFeature('esmfold2', 'affinity')).toBe(false);
    expect(engineSupportsFeature('boltz', 'affinity')).toBe(true);
    expect(engineSupportsFeature('protenix', 'affinity')).toBe(true);
    expect(engineSupportsFeature('protenix2dock', 'template', 'prediction')).toBe(true);
    expect(allowedConstraintTypesFor('protenix2dock', 'prediction')).toEqual(['bond', 'pocket']);
    expect(allowedConstraintTypesFor('protenix')).toEqual(['bond', 'pocket']);
    expect(allowedConstraintTypesFor('rfd4')).toEqual([]);
    expect(allowedConstraintTypesFor('unknown-engine')).toEqual([]);
  });
});
