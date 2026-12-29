import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import type { ProteinTemplateUpload } from '../../types/models';
import { PredictionPocket } from './PredictionPocket';
import { positionsInBox, targetPocketPoints } from './predictionPocketBox';
import { replacePocketPositions } from './predictionPocketConstraints';

const upload: ProteinTemplateUpload = {
  fileName: 'target.pdb', format: 'pdb', chainId: 'A', chainSequences: { A: 'MG' },
  content: [
    'ATOM      1  CA  MET A  31      10.000   0.000   0.000  1.00 50.00           C',
    'ATOM      2  CA  GLY A  52       1.000   0.000   0.000  1.00 50.00           C',
    'ATOM      3  CA  LYS B   1       0.000   0.000   0.000  1.00 50.00           C'
  ].join('\n')
};
const box = { centerX: 0, centerY: 0, centerZ: 0, sizeX: 2, sizeY: 4, sizeZ: 6 };

it('offers Box on the uploaded model and sequence selection only without a model', () => {
  const props = {
    target: 'B', binder: 'A', constraints: [], sequence: 'MG', disabled: false,
    onSelectionChange: vi.fn(), onPreviewPick: vi.fn()
  };
  const model = renderToStaticMarkup(<PredictionPocket {...props} upload={upload} />);
  expect(model).toContain('Define box</button>');
  expect(model).not.toContain('Add pocket residue');
  const sequence = renderToStaticMarkup(<PredictionPocket {...props} upload={null} />);
  expect(sequence).toContain('Add pocket residue 1 (M)');
  expect(sequence).not.toContain('<select');
  expect(sequence).not.toContain('Define box</button>');
});

it('maps author numbers to positions on the selected project target', () => {
  const positions = positionsInBox(targetPocketPoints(upload), box);
  expect(positions).toEqual([2]);
  const constraints = replacePocketPositions([], 'B', 'A', positions);
  expect(constraints).toMatchObject([{ binder: 'A', contacts: [['B', 2]] }]);
});

it('uses the selected template chain in mmCIF', () => {
  const content = [
    'data_model', 'loop_', '_atom_site.group_PDB', '_atom_site.label_atom_id', '_atom_site.label_comp_id',
    '_atom_site.label_asym_id', '_atom_site.auth_asym_id', '_atom_site.auth_seq_id',
    '_atom_site.Cartn_x', '_atom_site.Cartn_y', '_atom_site.Cartn_z',
    'ATOM CA MET X A 31 10 0 0', 'ATOM CA GLY X A 52 0 2 3', 'ATOM CA GLY A C 31 0 0 0', '#'
  ].join('\n');
  expect(positionsInBox(targetPocketPoints({ ...upload, content, format: 'cif' }), box)).toEqual([2]);
});

it('replaces and clears only the selected target and ligand', () => {
  const other = replacePocketPositions([], 'B', 'D', [1]);
  const first = replacePocketPositions(other, 'C', 'A', [7]);
  const next = replacePocketPositions(first, 'B', 'A', [1, 2]);
  const changed = replacePocketPositions(next, 'B', 'A', [2, 3, 3]);
  expect(changed[1]).toMatchObject({ id: first[1].id, contacts: [['C', 7], ['B', 2], ['B', 3]] });
  expect(replacePocketPositions(changed, 'B', 'A', [])).toEqual(first);
});
