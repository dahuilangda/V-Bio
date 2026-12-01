import { describe, expect, it } from 'vitest';
import { ENGINES, engineOptionsFor, engineSupportsFeature } from './engineCapabilities';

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
