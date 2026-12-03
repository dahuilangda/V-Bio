import { describe, expect, it } from 'vitest';
import type { InputComponent, ProteinTemplateUpload } from '../types/models';
import { DOCKING_ENGINE_ID, dockingEngineAvailable, hasTemplatedReceptorChain } from './dockingEngine';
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
});
