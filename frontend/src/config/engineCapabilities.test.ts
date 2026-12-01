import { describe, expect, it } from 'vitest';
import { ENGINES, engineOptionsFor } from './engineCapabilities';

describe('engine capabilities', () => {
  it('offers only structure engines for prediction', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value).sort())
      .toEqual(['alphafold3', 'boltz', 'esmfold2', 'mol1', 'protenix']);
  });

  it('keeps the design engine inside peptide design', () => {
    expect(engineOptionsFor({ workflow: 'prediction' }).map((option) => option.value)).not.toContain('rfd4');
    expect(ENGINES.rfd4.workflows).toEqual(['peptide_design']);
  });
});
