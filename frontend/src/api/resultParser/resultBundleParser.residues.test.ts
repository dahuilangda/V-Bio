import { describe, expect, it } from 'vitest';
import { residueMeansFromAtomPlddts } from './resultBundleParser';

describe('residueMeansFromAtomPlddts', () => {
  it('averages contiguous atom blocks into residue confidences', () => {
    expect(residueMeansFromAtomPlddts([10, 30, 80, 60, 40, 100, 50], [2, 3, 2])).toEqual([20, 60, 75]);
  });

  it('rejects sizes that do not cover the atom list exactly', () => {
    expect(residueMeansFromAtomPlddts([10, 30, 80], [2, 3])).toEqual([]);
    expect(residueMeansFromAtomPlddts([10, 30, 80], [2])).toEqual([]);
    expect(residueMeansFromAtomPlddts([], [1])).toEqual([]);
  });
});
