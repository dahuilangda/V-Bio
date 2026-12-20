export type MetricBand = 'Low' | 'Medium' | 'High';

export function solubilityBand(fraction: number | null): MetricBand | '—' {
  if (fraction === null || !Number.isFinite(fraction) || fraction <= 0 || fraction >= 1) return '—';
  const ratio = Math.round((1 / fraction - 1) * 1e6) / 1e6;
  return ratio > 3.25 ? 'Low' : ratio < 3 ? 'High' : 'Medium';
}

export function oralBands(candidates: ReadonlyArray<{ oralScore: number | null }>) {
  const scores = candidates.flatMap(({ oralScore }) => oralScore === null ? [] : [oralScore]).sort((a, b) => a - b);
  const bands = new Map<number, MetricBand>();
  if (scores.length < 2 || scores[0] === scores[scores.length - 1]) return bands;
  for (let start = 0; start < scores.length;) {
    let end = start + 1;
    while (scores[end] === scores[start]) end += 1;
    const rank = (start + end) / (2 * scores.length);
    bands.set(scores[start], rank < 1 / 3 ? 'Low' : rank > 2 / 3 ? 'High' : 'Medium');
    start = end;
  }
  return bands;
}
