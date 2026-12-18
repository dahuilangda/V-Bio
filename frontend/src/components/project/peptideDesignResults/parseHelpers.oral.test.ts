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
});
