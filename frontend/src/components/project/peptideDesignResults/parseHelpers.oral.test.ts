import { describe, expect, it } from 'vitest';
import { buildCandidateRows, dedupeRawCandidateRows, parseCandidateRows } from './parseHelpers';

describe('peptide candidate oral fields', () => {
  it('read the oral score and Pareto rank of an oral run and stay empty otherwise', () => {
    const candidates = parseCandidateRows([
      { peptide_sequence: 'VLPLVLPL', permeability_version: 1, permeability_score: 0.82, pareto_rank: 1, pareto_third_objective: 'polar_floor' },
      { peptide_sequence: 'AAAAAPAA' }
    ], 'result', 'UNSCORED', 'model');
    expect(candidates[0].permeabilityVersion).toBe(1);
    expect(candidates.map((candidate) => candidate.paretoAxis)).toEqual(['polar_floor', undefined]);
    expect(candidates.map((candidate) => [candidate.oralScore, candidate.paretoRank])).toEqual([
      [0.82, 1],
      [null, null]
    ]);
  });

  it('preserves distinct modifications and the exported front ahead of higher scores', () => {
    const rows = ['XAA', 'NLE'].map((ccd, index) => ({
      rank: index + 1, generation: 2, peptide_sequence: 'AVLFIP', modifications: [{ position: 2, ccd }],
      score: 0.5 + 0.3 * index, pareto_rank: index + 1, oral_score: 0.7
    }));
    const candidates = buildCandidateRows(dedupeRawCandidateRows([...rows, ...rows]), rows, 'SUCCESS', 'model');
    expect(candidates.map((row) => row.modifications[0].ccd)).toEqual(['XAA', 'NLE']);
    expect(candidates.map((row) => row.paretoRank)).toEqual([1, 2]);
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

it('keeps the solubility front without adding a permeability score', () => {
  const [candidate] = parseCandidateRows([
    { peptide_sequence: 'AVLFIP', pareto_rank: 1, solubility_basis: 'carbon_polar_ratio', solubility_value: 3.1 }
  ], 'result', 'UNSCORED', 'model');
  expect(candidate).toMatchObject({ oralScore: null, paretoRank: 1, paretoAxis: 'carbon_polar_ratio', solubilityValue: 3.1 });
});
