import type { ProteinModification } from '../../types/models';
import { randomId } from '../../utils/projectInputs';
import { BUILT_IN_PROTEIN_MODIFICATIONS, NATURAL_AMINO_ACID_RESIDUES } from './residueCatalog';

const codes: Record<string, string> = {
  A: 'DAL', R: 'DAR', N: 'DSG', D: 'DAS', C: 'DCY', Q: 'DGN', E: 'DGL', H: 'DHI', I: 'DIL',
  L: 'DLE', K: 'DLY', M: 'MED', F: 'DPN', P: 'DPR', S: 'DSN', T: 'DTH', W: 'DTR', Y: 'DTY', V: 'DVA'
};

const entries = NATURAL_AMINO_ACID_RESIDUES.filter(({ baseResidue }) => codes[baseResidue])
  .map(({ baseResidue, label }) => ({
    ccd: codes[baseResidue], baseResidue, label: 'D-' + label.toLowerCase(), group: 'D-amino acid'
  }));

export const isDResidue = (mod: ProteinModification) =>
  mod.inputMethod === 'ccd' && entries.some(({ ccd }) => ccd === mod.ccd);

export const dockingCatalog = [
  ...BUILT_IN_PROTEIN_MODIFICATIONS.filter(({ ccd }) => !entries.some(entry => entry.ccd === ccd)),
  ...entries
];

export function availableDSites(sequence: string, modifications: ProteinModification[]) {
  const occupied = new Set(modifications.map(mod => mod.position));
  return Array.from(sequence.replace(/\s+/g, '').toUpperCase()).flatMap((baseResidue, index) => {
    const entry = entries.find(item => item.baseResidue === baseResidue);
    return entry && !occupied.has(index + 1) ? [{ position: index + 1, entry }] : [];
  });
}

export function addDResidues(sequence: string, modifications: ProteinModification[], position?: number) {
  const length = sequence.replace(/\s+/g, '').length;
  const result = [...modifications];
  for (const { position: site, entry } of availableDSites(sequence, modifications)) {
    if (position !== undefined && position !== site) continue;
    result.push({
      id: randomId(), position: site, inputMethod: 'ccd', baseResidue: entry.baseResidue, ccd: entry.ccd, label: entry.label,
      terminal: site === 1 ? 'n_term' : site === length ? 'c_term' : 'internal'
    });
  }
  return result;
}
