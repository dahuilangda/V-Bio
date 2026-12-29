import { expect, it } from 'vitest';
import { pocketPositions, togglePocketResidue } from './predictionPocketConstraints';

it('binds the selected ligand to positions on the target regardless of component order', () => {
  const constraints = togglePocketResidue([], 'B', 'A', 3);
  expect(constraints).toMatchObject([{ type: 'pocket', binder: 'A', contacts: [['B', 3]] }]);
  const next = togglePocketResidue(constraints, 'B', 'A', 5);
  expect(next).toHaveLength(1);
  expect(pocketPositions(next, 'B', 'A')).toEqual([3, 5]);
  expect(pocketPositions(next, 'A', 'B')).toEqual([]);
  expect(togglePocketResidue(next, 'B', 'A', 5)).toEqual(constraints);
  expect(togglePocketResidue(constraints, 'B', 'A', 3)).toEqual([]);
});

it('preserves other contacts and pocket settings', () => {
  const constraints = togglePocketResidue([], 'C', 'A', 2);
  const next = togglePocketResidue(constraints, 'B', 'A', 1);
  expect(togglePocketResidue(next, 'B', 'A', 1)).toEqual(constraints);
  expect(togglePocketResidue(next, 'B', 'B', 1)).toBe(next);
});
