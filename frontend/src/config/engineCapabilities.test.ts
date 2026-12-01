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

describe('workflow overrides', () => {
  it('narrows protenix2dock to a binder-cyclic scaffold engine for prediction only', () => {
    expect(engineCapability('protenix2dock', 'prediction')).toMatchObject({
      constraints: { bond: 'hard' },
      features: { pocket: false, custom_ccd: false, ncaa: false, cyclic: true, template: true, msa: true },
      modification_support: { standard_ccd: false, custom_residue_upload: false },
    });
    expect(engineCapability('protenix2dock')).toBe(ENGINES.protenix2dock);
    expect(engineCapability('protenix2dock', 'peptide_design')).toBe(ENGINES.protenix2dock);
    expect(engineCapability('protenix', 'prediction')).toBe(ENGINES.protenix);
  });

  it('drives feature and constraint lookups by workflow', () => {
    expect(engineSupportsFeature('protenix2dock', 'pocket', 'prediction')).toBe(false);
    expect(engineSupportsFeature('protenix2dock', 'pocket', 'peptide_design')).toBe(true);
    expect(engineSupportsFeature('protenix2dock', 'template', 'prediction')).toBe(true);
    expect(allowedConstraintTypesFor('protenix2dock', 'prediction')).toEqual(['bond']);
    expect(allowedConstraintTypesFor('protenix2dock', 'peptide_design')).toEqual(['bond', 'pocket']);
    expect(allowedConstraintTypesFor('protenix')).toEqual(['bond', 'pocket']);
    expect(allowedConstraintTypesFor('rfd4')).toEqual([]);
    expect(allowedConstraintTypesFor('unknown-engine')).toEqual([]);
  });
});
