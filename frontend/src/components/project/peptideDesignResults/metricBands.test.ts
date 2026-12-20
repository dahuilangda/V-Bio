import { expect, it } from 'vitest';
import { oralBands, solubilityBand } from './metricBands';

it('keeps the solubility boundaries inside the middle band', () => {
  expect([null, 0, 1, NaN].map(solubilityBand)).toEqual(['—', '—', '—', '—']);
  expect([0.21, 0.235294118, 0.25, 0.3].map(solubilityBand)).toEqual(['Low', 'Medium', 'Medium', 'High']);
});

it('groups ties across the whole result and omits missing scores', () => {
  const scores = [0.8, null, 0, 0.4, 0.4].map((oralScore) => ({ oralScore }));
  expect([...oralBands(scores)]).toEqual([[0, 'Low'], [0.4, 'Medium'], [0.8, 'High']]);
  expect(oralBands(scores.slice(3)).size).toBe(0);
});
