import { expect, it } from 'vitest';
import { oralBands, polarBand } from './metricBands';

it('keeps the polar fraction boundaries inside the middle band', () => {
  expect([0, 0.214, 0.247, 1].map(polarBand)).toEqual(['Low', 'Medium', 'Medium', 'High']);
});

it('groups ties across the whole result and omits missing scores', () => {
  const scores = [0.8, null, 0, 0.4, 0.4].map((oralScore) => ({ oralScore }));
  expect([...oralBands(scores)]).toEqual([[0, 'Low'], [0.4, 'Medium'], [0.8, 'High']]);
  expect(oralBands(scores.slice(3)).size).toBe(0);
});
