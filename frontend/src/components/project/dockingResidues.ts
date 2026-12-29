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

const nonDEntries = BUILT_IN_PROTEIN_MODIFICATIONS.filter(item => item.group !== 'D-amino acid');

export function dockingCatalog(residue: string) {
  const entry = entries.find(item => item.baseResidue === residue);
  return entry ? [entry, ...nonDEntries] : nonDEntries;
}

export function applyDToAvailableSites(sequence: string, mods: ProteinModification[], current: ProteinModification) {
  const baseResidue = sequence.replace(/\s+/g, '').toUpperCase()[current.position - 1];
  const entry = entries.find(item => item.baseResidue === baseResidue);
  if (!entry || current.inputMethod !== 'ccd') return mods;
  const updated = mods.map(mod => mod.id === current.id
    ? { ...mod, baseResidue, ccd: entry.ccd, label: entry.label }
    : mod);
  return addDResidues(sequence, updated);
}

export function nextModificationPosition(sequence: string, mods: ProteinModification[]) {
  const occupied = new Set(mods.map(mod => mod.position));
  let first = 0;
  const residues = sequence.replace(/\s+/g, '').toUpperCase();
  for (let i = 0; i < residues.length; i++) {
    if (occupied.has(i + 1)) continue;
    if (codes[residues[i]]) return i + 1;
    first ||= i + 1;
  }
  return first;
}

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
