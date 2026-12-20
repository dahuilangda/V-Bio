import { describe, expect, it } from 'vitest';
import { parseCandidateRows } from './parseHelpers';

describe('peptide candidate oral fields', () => {
  it('read the oral score and Pareto rank of an oral run and stay empty otherwise', () => {
    const candidates = parseCandidateRows([
      { peptide_sequence: 'VLPLVLPL', oral_score: 0.82, pareto_rank: 1 },
      { peptide_sequence: 'AAAAAPAA' }
    ], 'result', 'UNSCORED', 'model');
    expect(candidates.map((candidate) => [candidate.oralScore, candidate.paretoRank])).toEqual([
      [0.82, 1],
      [null, null]
    ]);
  });

  it('preserves unscaled Balance and leaves unsupported reports empty', () => {
    const rows = [{ version: 1, balance: { index: 31.25 } }, { version: 2, balance: { index: 3 } }, { version: 1, balance: { index: NaN } }, null, undefined];
    const candidates = parseCandidateRows(
      rows.map((composition, rank) => ({ rank: rank + 1, peptide_sequence: 'AVLFIP', composition })),
      'result', 'UNSCORED', 'model'
    );
    expect(candidates.map((candidate) => candidate.peptideBalance)).toEqual([31.25, null, null, null, null]);
  });

  it('distinguishes observations, reference distributions and missing evidence', () => {
    const reference = { status: 'reference', q25_um: 5, median_um: 30, q75_um: 65, n: 20, documents: 3, ph: 7.4 };
    const rows = [reference, { ...reference, n: 3 }, { status: 'measured', observations: [{ um: 25, ph: 7.1, assay: 'a' }] }];
    const candidates = parseCandidateRows(
      rows.map((solubility, rank) => ({
        rank: rank + 1, peptide_sequence: 'AVLFIP', composition: { version: 1, balance: { index: 40 }, solubility }
      })),
      'result', 'UNSCORED', 'model'
    );
    expect(candidates.map((candidate) => candidate.solubility.label)).toEqual(['Ref. 5–65 µM', 'Unknown', '25 µM measured']);
    expect(candidates[2].solubility.detail).toContain('pH 7.1');
  });
});
