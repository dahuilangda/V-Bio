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

  it('normalizes legacy polarity and leaves unsupported reports empty', () => {
    const rows = [{ version: 1, balance: { index: 31.25 } }, { version: 2, balance: { index: 3 } }, { version: 1, balance: { index: NaN } }, null, undefined];
    const candidates = parseCandidateRows(
      rows.map((composition, rank) => ({ rank: rank + 1, peptide_sequence: 'AVLFIP', composition })),
      'result', 'UNSCORED', 'model'
    );
    expect(candidates.map((candidate) => candidate.polarFraction)).toEqual([31.25 / 131.25, null, null, null, null]);
  });

  it('reads bounded polar fractions and converts legacy values above 100', () => {
    const rows = [{ polar_fraction: 0 }, { polar_fraction: 1 }, { polar_fraction: 1.01 }, { index: 150 }, { index: -1 }];
    const candidates = parseCandidateRows(
      rows.map((balance, rank) => ({ rank: rank + 1, peptide_sequence: 'AVLFIP', composition: { version: 1, balance } })),
      'result', 'UNSCORED', 'model'
    );
    expect(candidates.map((candidate) => candidate.polarFraction)).toEqual([0, 1, null, 0.6, null]);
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
    expect(candidates.map((candidate) => candidate.solubility?.label)).toEqual([undefined, undefined, '25 µM · pH 7.1']);
    expect(candidates[2].solubility?.detail).toContain('pH 7.1');
  });
});
