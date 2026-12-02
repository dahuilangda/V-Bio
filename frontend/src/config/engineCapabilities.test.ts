import { describe, expect, it } from 'vitest';
import {
  allowedConstraintTypesFor,
  ENGINES,
  engineCapability,
  engineOptionsFor,
  engineSupportsFeature
} from './engineCapabilities';

describe('engine capabilities', () => {
  it('offers only structure engines for prediction', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value).sort())
      .toEqual(['alphafold3', 'boltz', 'esmfold2', 'mol1', 'protenix', 'protenix2dock']);
  });

  it('keeps the design engine inside peptide design', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value)).not.toContain('rfd4');
    expect(ENGINES.rfd4.workflows).toEqual(['peptide_design']);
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
