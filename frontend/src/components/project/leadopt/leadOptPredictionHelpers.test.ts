import { describe, expect, it } from 'vitest';
import {
  extractPredictionMetricsFromStatusInfo,
  findPairPae,
  normalizePae,
  readPairPaeForChains
} from './leadOptPredictionHelpers';

describe('lead optimization PAE', () => {
  it('reads no value where the payload has none', () => {
    expect([null, undefined, '', '  ', true, false, -1, 'x', Number.NaN].map(normalizePae)).toEqual(
      [null, null, null, null, null, null, null, null, null]
    );
    expect([0, 4.5, '3', '2.5'].map(normalizePae)).toEqual([0, 4.5, 3, 2.5]);
    expect(readPairPaeForChains({ chain_ids: ['A', 'B'], chain_pair_pae: [[1, null], [3, 4]] }, 'A', 'B', ['A', 'B'])).toBe(3);
  });

  it('takes the chain pair entry before any scalar', () => {
    const confidence = { chain_ids: ['A', 'B'], chain_pair_pae: [[1, 2], [3, 4]], complex_pde: 9 };
    expect(readPairPaeForChains(confidence, 'A', 'B', ['A', 'B'])).toBe(2);
  });

  it('prefers pair scalars, then the interface error, before any global mean', () => {
    expect(findPairPae({ pae: 6.86, complex_pae: 6.86, gpde: 3.2, complex_pde: 1.41, pair_pae: 0.9 }, 'A', 'B')).toBe(0.9);
    expect(findPairPae({ pae: 6.86, complex_pae: 6.86, gpde: 3.2, complex_pde: 1.41 }, 'A', 'B')).toBe(1.41);
    expect(findPairPae({ pae: 6.86, complex_pae: 6.86, gpde: 3.2 }, 'A', 'B')).toBe(3.2);
    expect(findPairPae({ complex_pae: 6.86, pae: 7 }, 'A', 'B')).toBe(6.86);
    expect(findPairPae({ iptm: 0.7 }, 'A', 'B')).toBeNull();
  });

  it('reads the compact metrics of a status payload in the same order', () => {
    const metrics = extractPredictionMetricsFromStatusInfo(
      { compact_metrics: { gpde: 3.2, complex_pae: 6.86, pae: 6.86 } },
      'A',
      'B'
    );
    expect(metrics.pairPae).toBe(3.2);
  });
});
