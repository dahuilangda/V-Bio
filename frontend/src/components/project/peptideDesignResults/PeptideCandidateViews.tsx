import { memo, useCallback, useMemo, type KeyboardEvent, type MouseEvent } from 'react';
import {
  buildPeptideLigandViewTokens,
  confidenceTone,
  formatInterfaceMetric,
  formatPlddt,
  formatScore,
  scoreConfidencePercent,
  toneForPlddtValue,
  type PeptideDesignCandidate
} from './parseHelpers';
import './PeptideCandidateViews.css';

export const POLAR_FRACTION_DESCRIPTION = 'Adjusted (N + O) / (N + O + C). Excludes non-donor peptide amide N and peptide carbonyl C. Composition only, on a 0–1 scale.';

interface PeptideCandidateTableRowProps {
  candidate: PeptideDesignCandidate;
  isSelected: boolean;
  isCardMode: boolean;
  scoreMin: number | null;
  scoreMax: number | null;
  showOral: boolean;
  showPolarFraction: boolean;
  showSolubility: boolean;
  onOpen: (candidateId: string) => void;
  onSelect: (candidateId: string) => void;
}

export const PeptideCandidateTableRow = memo(function PeptideCandidateTableRow({
  candidate,
  isSelected,
  isCardMode,
  scoreMin,
  scoreMax,
  showOral,
  showPolarFraction,
  showSolubility,
  onOpen,
  onSelect
}: PeptideCandidateTableRowProps) {
  const scoreTone = confidenceTone(scoreConfidencePercent(candidate.score, scoreMin, scoreMax));
  const plddtTone = confidenceTone(candidate.plddt);
  const iptmTone = confidenceTone(candidate.iptm === null ? null : candidate.iptm * 100);
  const ipsaeTone = confidenceTone(candidate.ipsae === null ? null : candidate.ipsae * 100);
  const oralTone = confidenceTone(candidate.oralScore === null ? null : candidate.oralScore * 100);
  const sequenceRows = useMemo(() => {
    const sequenceTokens = buildPeptideLigandViewTokens(candidate.sequence, candidate.modifications);
    return Array.from(
      { length: Math.ceil(sequenceTokens.length / 10) },
      (_, rowIdx) => sequenceTokens.slice(rowIdx * 10, rowIdx * 10 + 10)
    );
  }, [candidate.modifications, candidate.sequence]);
  const handleRowClick = useCallback(() => {
    if (isCardMode) onSelect(candidate.id);
  }, [candidate.id, isCardMode, onSelect]);
  const handleOpen = useCallback((event: MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    onOpen(candidate.id);
  }, [candidate.id, onOpen]);

  return (
    <tr
      className={isSelected ? 'selected' : ''}
      onClick={handleRowClick}
    >
      <td className="col-rank">{candidate.rank}</td>
      <td className="col-actions peptide-col-open">
        <button
          type="button"
          className="peptide-ligand-preview-btn"
          title="Open in 3D card view"
          aria-label="Open in 3D card view"
          onClick={handleOpen}
        >
          <span className="peptide-ligand-preview-track">
            {sequenceRows.length > 0 ? (
              sequenceRows.map((rowTokens, rowIdx) => (
                <span className="peptide-ligand-preview-row" key={`${candidate.id}-ligand-view-row-${rowIdx}`}>
                  {rowTokens.map((token, idx) => {
                    const residueIdx = rowIdx * 10 + idx;
                    const residuePlddt = candidate.residuePlddts[residueIdx] ?? null;
                    const residueTone = toneForPlddtValue(residuePlddt);
                    const isModified = Boolean(token.modifiedLabel);
                    const title = isModified
                      ? `#${residueIdx + 1} ${token.residue} -> ${token.modifiedLabel} | pLDDT ${residuePlddt === null ? '-' : residuePlddt.toFixed(1)}`
                      : `#${residueIdx + 1} ${token.residue} | pLDDT ${residuePlddt === null ? '-' : residuePlddt.toFixed(1)}`;
                    return (
                      <span className="peptide-ligand-preview-node-wrap" key={`${candidate.id}-ligand-view-${residueIdx}`}>
                        {idx > 0 ? (
                          <span className={`peptide-ligand-preview-link tone-${residueTone}`} aria-hidden="true" />
                        ) : null}
                        <span
                          className={`peptide-ligand-preview-node tone-${residueTone}${isModified ? ' is-modified' : ''}`}
                          title={title}
                        >
                          {token.displayResidue}
                        </span>
                      </span>
                    );
                  })}
                </span>
              ))
            ) : (
              <span className="peptide-ligand-preview-empty">-</span>
            )}
          </span>
        </button>
      </td>
      <td className="col-n">{candidate.generation !== null ? candidate.generation : '-'}</td>
      <td className="col-len">{candidate.sequence ? candidate.sequence.length : '-'}</td>
      <td className="col-delta">
        <span className={`peptide-table-value conf-tone-${scoreTone}`}>{formatScore(candidate.score)}</span>
      </td>
      <td className="col-insights peptide-col-metric">
        <span className={`peptide-table-value conf-tone-${plddtTone}`}>{formatPlddt(candidate.plddt)}</span>
      </td>
      <td className="col-insights peptide-col-metric">
        <span className={`peptide-table-value conf-tone-${iptmTone}`}>{formatInterfaceMetric(candidate.iptm)}</span>
      </td>
      <td className="col-insights peptide-col-metric">
        <span className={`peptide-table-value conf-tone-${ipsaeTone}`}>{formatInterfaceMetric(candidate.ipsae)}</span>
      </td>
      {showOral ? (
        <td className="col-insights peptide-col-metric">
          <span className={`peptide-table-value conf-tone-${oralTone}`}>
            {candidate.oralScore === null ? '-' : formatInterfaceMetric(candidate.oralScore)}
          </span>
          {candidate.paretoRank === 1 ? <span className="peptide-pareto-tag">Front</span> : null}
        </td>
      ) : null}
      {showPolarFraction ? (
        <td className="col-insights peptide-col-metric" title={POLAR_FRACTION_DESCRIPTION}>
          <span className="peptide-table-value">{candidate.polarFraction?.toFixed(3) ?? '—'}</span>
        </td>
      ) : null}
      {showSolubility ? (
        <td className="col-insights peptide-solubility" title={candidate.solubility?.detail}>
          <span className="peptide-table-value">{candidate.solubility?.label ?? '—'}</span>
        </td>
      ) : null}
    </tr>
  );
});

interface PeptideCandidateCardProps {
  candidate: PeptideDesignCandidate;
  isSelected: boolean;
  scoreMin: number | null;
  scoreMax: number | null;
  onSelect: (candidateId: string) => void;
}

export const PeptideCandidateCard = memo(function PeptideCandidateCard({
  candidate,
  isSelected,
  scoreMin,
  scoreMax,
  onSelect
}: PeptideCandidateCardProps) {
  const scoreTone = confidenceTone(scoreConfidencePercent(candidate.score, scoreMin, scoreMax));
  const plddtTone = confidenceTone(candidate.plddt);
  const iptmTone = confidenceTone(candidate.iptm === null ? null : candidate.iptm * 100);
  const ipsaeTone = confidenceTone(candidate.ipsae === null ? null : candidate.ipsae * 100);
  const oralTone = confidenceTone(candidate.oralScore === null ? null : candidate.oralScore * 100);
  const sequenceTokens = useMemo(
    () => buildPeptideLigandViewTokens(candidate.sequence, candidate.modifications),
    [candidate.modifications, candidate.sequence]
  );
  const handleSelect = useCallback(() => {
    onSelect(candidate.id);
  }, [candidate.id, onSelect]);
  const handleKeyDown = useCallback((event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    onSelect(candidate.id);
  }, [candidate.id, onSelect]);

  return (
    <article
      className={`lead-opt-result-card peptide-result-card${isSelected ? ' selected' : ''}`}
      onClick={handleSelect}
      onKeyDown={handleKeyDown}
      role="button"
      tabIndex={0}
      aria-label={`Open peptide card ${candidate.rank}`}
    >
      <div className="peptide-card-heading">
        <strong>#{candidate.rank}</strong>
        {candidate.generation !== null && <span>Gen {candidate.generation}</span>}
        <span>{sequenceTokens.length} aa</span>
        {candidate.paretoRank === 1 && <span className="peptide-pareto-tag">Front</span>}
        <span className="peptide-card-score">Score <strong className={`peptide-table-value conf-tone-${scoreTone}`}>{formatScore(candidate.score)}</strong></span>
      </div>
      <div className="peptide-card-sequence">
        {sequenceTokens.map((token, index) => {
          const confidence = candidate.residuePlddts[index] ?? null;
          const title = [
            '#' + (index + 1) + ' ' + token.residue,
            token.modifiedLabel,
            confidence !== null && 'pLDDT ' + confidence.toFixed(1)
          ].filter(Boolean).join(' · ');
          return (
            <span
              key={index}
              className={`peptide-ligand-preview-node tone-${toneForPlddtValue(confidence)}${token.modifiedLabel ? ' is-modified' : ''}`}
              title={title}
            >
              {token.displayResidue}
            </span>
          );
        })}
      </div>
      <dl className="peptide-card-properties">
        <div><dt>pLDDT</dt><dd className={`peptide-table-value conf-tone-${plddtTone}`}>{formatPlddt(candidate.plddt)}</dd></div>
        <div><dt>ipTM</dt><dd className={`peptide-table-value conf-tone-${iptmTone}`}>{formatInterfaceMetric(candidate.iptm)}</dd></div>
        <div><dt>ipSAE</dt><dd className={`peptide-table-value conf-tone-${ipsaeTone}`}>{formatInterfaceMetric(candidate.ipsae)}</dd></div>
        {candidate.oralScore !== null && (
          <div className="peptide-card-property"><dt>Oral</dt><dd className={`peptide-table-value conf-tone-${oralTone}`}>{formatInterfaceMetric(candidate.oralScore)}</dd></div>
        )}
        {candidate.polarFraction !== null && (
          <div className="peptide-card-property" title={POLAR_FRACTION_DESCRIPTION}><dt>Polar fraction</dt><dd>{candidate.polarFraction.toFixed(3)}</dd></div>
        )}
        {candidate.solubility && (
          <div className="peptide-solubility" title={candidate.solubility.detail}>
            <dt>Solubility</dt><dd>{candidate.solubility.label}</dd>
          </div>
        )}
      </dl>
    </article>
  );
});
