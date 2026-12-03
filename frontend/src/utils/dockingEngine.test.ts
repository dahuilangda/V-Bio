import { describe, expect, it } from 'vitest';
import type { InputComponent, ProteinTemplateUpload } from '../types/models';
import {
  DOCKING_ENGINE_ID,
  dockingEngineAvailable,
  hasTemplatedReceptorChain,
  replacementEngine
} from './dockingEngine';
import { PEPTIDE_DESIGNED_LIGAND_TOKEN } from './projectInputs';

function protein(id: string, sequence = 'ACDEFGHIK'): InputComponent {
  return { id, type: 'protein', sequence, numCopies: 1, cyclic: false, useMsa: true, modifications: [] } as InputComponent;
}

const upload: ProteinTemplateUpload = {
  fileName: 'receptor.pdb', format: 'pdb', content: 'ATOM 1', chainId: 'A', chainSequences: { A: 'ACDEFGHIK' }
};
const emptyUpload: ProteinTemplateUpload = { ...upload, content: '' };

describe('dockingEngine', () => {
  it('is unavailable when the only chain is the designed peptide and nothing is templated', () => {
    const components = [protein('p1')];
    expect(dockingEngineAvailable(components, {}, PEPTIDE_DESIGNED_LIGAND_TOKEN)).toBe(false);
    expect(dockingEngineAvailable(components, {}, null)).toBe(false);
  });

  it('is available when a non-peptide chain carries a template', () => {
    const components = [protein('receptor'), protein('peptide')];
    expect(dockingEngineAvailable(components, { receptor: upload }, 'B')).toBe(true);
    expect(dockingEngineAvailable(components, { receptor: upload }, PEPTIDE_DESIGNED_LIGAND_TOKEN)).toBe(true);
  });

  it('ignores a template on the designed peptide itself', () => {
    const components = [protein('receptor'), protein('peptide')];
    expect(dockingEngineAvailable(components, { peptide: upload }, 'B')).toBe(false);
  });

  it('treats a template without content as absent', () => {
    const components = [protein('receptor'), protein('peptide')];
    expect(hasTemplatedReceptorChain(components, { receptor: emptyUpload }, 'B')).toBe(false);
  });

  it('exposes a stable engine id', () => {
    expect(DOCKING_ENGINE_ID).toBe('protenix2dock');
  });

  it('prefers Protenix as the replacement and never returns the docking engine', () => {
    const lLinear = [{ value: 'boltz' }, { value: 'alphafold3' }, { value: 'protenix' }, { value: DOCKING_ENGINE_ID }];
    expect(replacementEngine(lLinear)).toBe('protenix');
    const dCyclic = [{ value: 'protenix' }, { value: DOCKING_ENGINE_ID }];
    expect(replacementEngine(dCyclic)).toBe('protenix');
  });

  it('falls back to the first remaining engine when Protenix is not offered', () => {
    expect(replacementEngine([{ value: 'alphafold3' }, { value: 'boltz' }])).toBe('alphafold3');
    expect(replacementEngine([{ value: 'esmfold2' }, { value: 'boltz' }])).toBe('esmfold2');
  });

  it('returns null when the docking engine is the only option', () => {
    expect(replacementEngine([{ value: DOCKING_ENGINE_ID }])).toBeNull();
    expect(replacementEngine([])).toBeNull();
  });
});
