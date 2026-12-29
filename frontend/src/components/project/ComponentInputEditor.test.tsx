import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import type { ProteinModification } from '../../types/models';
import { ComponentInputEditor } from './ComponentInputEditor';
import { applyDToAvailableSites, nextModificationPosition } from './dockingResidues';

const sequence = 'IWGIGCNP';
const custom: ProteinModification[] = [1, 2, 6, 8].map(position => ({
  id: String(position), position, ccd: 'U' + position, baseResidue: sequence[position - 1], inputMethod: 'jsme'
}));
const row: ProteinModification = { id: 'new', position: 4, ccd: 'AIB', inputMethod: 'ccd', baseResidue: 'I' };

function editor(mode: 'fixed' | 'fit', modifications: ProteinModification[]) {
  return renderToStaticMarkup(
    <ComponentInputEditor
      components={[{ type: 'protein', id: 'ligand', numCopies: 1, sequence, modifications }]}
      docking={{ componentId: 'ligand', mode }}
      onChange={vi.fn()}
    />
  );
}

it('offers only the matching D residue in the built-in modification list', () => {
  const html = editor('fit', [row]);
  expect(html).toContain('D-isoleucine (DIL)');
  expect(html).toContain('D at all available positions');
  expect(html).not.toContain('Add D-amino acid');
  expect(html).not.toContain('D-alanine');
  expect(editor('fit', [{ ...row, position: 3 }])).not.toContain('D-amino acid');
});

it('explains whole-peptide changes only for Fixed', () => {
  expect(editor('fixed', [])).not.toContain('whole peptide');
  expect(editor('fixed', [row])).toContain('whole peptide');
  expect(editor('fixed', [row])).not.toContain('D at all available positions');
  expect(editor('fixed', [{ ...row, ccd: 'DIL' }])).toContain('Remove all D modifications');
});

it('preserves existing custom sites and the active row when applying D to available sites', () => {
  expect(nextModificationPosition(sequence, custom)).toBe(4);
  const result = applyDToAvailableSites(sequence, [...custom, row], row);
  expect(result.slice(0, 4)).toEqual(custom);
  expect(result.slice(4)).toMatchObject([{ id: 'new', position: 4, ccd: 'DIL' }, { position: 7, ccd: 'DSG' }]);
  expect(nextModificationPosition(sequence, result)).toBe(3);
});
