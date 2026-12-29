import { expect, it } from 'vitest';
import { addDResidues, availableDSites, isDResidue } from './dockingResidues';

it('leaves unselected sites natural and skips glycine', () => {
  const mods = addDResidues('AGK', [], 3);
  expect(mods.map(mod => mod.ccd)).toEqual(['DLY']);
  expect(availableDSites('AGK', mods).map(site => site.position)).toEqual([1]);
  expect(addDResidues('AGK', mods).map(mod => mod.ccd)).toEqual(['DLY', 'DAL']);
});

it('keeps custom modifications when applying or removing D residues', () => {
  const custom = { id: 'custom', inputMethod: 'jsme' as const, ccd: 'U1234', baseResidue: 'S', position: 2 };
  const mods = addDResidues('ASW', [custom]);
  expect(mods.map(mod => mod.ccd)).toEqual(['U1234', 'DAL', 'DTR']);
  expect(mods.filter(mod => !isDResidue(mod))).toEqual([custom]);
  expect(addDResidues('ASW', mods)).toEqual(mods);
});
