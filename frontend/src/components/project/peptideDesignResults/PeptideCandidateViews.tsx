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

export const BALANCE_DESCRIPTION = 'N and O atoms excluding non-donor peptide amide N per 100 carbons excluding peptide carbonyl C. Compare similar scaffolds only.';

interface PeptideCandidateTableRowProps {
  candidate: PeptideDesignCandidate;
  isSelected: boolean;
  isCardMode: boolean;
  scoreMin: number | null;
  scoreMax: number | null;
  showOral: boolean;
  showBalance: boolean;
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
  showBalance,
  onOpen,
  onSelect
}: PeptideCandidateTableRowProps) {
  const scoreTone = confidenceTone(scoreConfidencePercent(candidate.score, scoreMin, scoreMax));
  const plddtTone = confidenceTone(candidate.plddt);
  const interfaceTone = confidenceTone(
    candidate.interfaceMetric === null ? null : candidate.interfaceMetric * 100
  );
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
        <span className={`peptide-table-value conf-tone-${interfaceTone}`}>
          {formatInterfaceMetric(candidate.interfaceMetric)}
        </span>
      </td>
      {showOral ? (
        <td className="col-insights peptide-col-metric">
          <span className={`peptide-table-value conf-tone-${oralTone}`}>
            {candidate.oralScore === null ? '-' : formatInterfaceMetric(candidate.oralScore)}
          </span>
          {candidate.paretoRank === 1 ? <span className="peptide-pareto-tag">Front</span> : null}
        </td>
      ) : null}
      {showBalance ? (
        <>
          <td className="col-insights peptide-col-metric" title={BALANCE_DESCRIPTION}>
            <span className="peptide-table-value">{candidate.peptideBalance?.toFixed(2) ?? '—'}</span>
          </td>
          <td className="col-insights peptide-solubility" title={candidate.solubility.detail}>
            <span className="peptide-table-value" aria-label={candidate.solubility.detail}>{candidate.solubility.label}</span>
            {candidate.solubility.context && <small>{candidate.solubility.context}</small>}
          </td>
        </>
      ) : null}
    </tr>
  );
});

interface PeptideCandidateCardProps {
  candidate: PeptideDesignCandidate;
  isSelected: boolean;
  scoreMin: number | null;
  scoreMax: number | null;
  isIpsaeVisible: boolean;
  onSelect: (candidateId: string) => void;
}

export const PeptideCandidateCard = memo(function PeptideCandidateCard({
  candidate,
  isSelected,
  scoreMin,
  scoreMax,
  isIpsaeVisible,
  onSelect
}: PeptideCandidateCardProps) {
  const scoreTone = confidenceTone(scoreConfidencePercent(candidate.score, scoreMin, scoreMax));
  const plddtTone = confidenceTone(candidate.plddt);
  const iptmTone = confidenceTone(candidate.iptm === null ? null : candidate.iptm * 100);
  const ipsaeTone = confidenceTone(candidate.ipsae === null ? null : candidate.ipsae * 100);
  const oralTone = confidenceTone(candidate.oralScore === null ? null : candidate.oralScore * 100);
  const sequenceRows = useMemo(() => {
    const sequenceTokens = buildPeptideLigandViewTokens(candidate.sequence, candidate.modifications);
    return Array.from(
      { length: Math.ceil(sequenceTokens.length / 5) },
      (_, rowIdx) => sequenceTokens.slice(rowIdx * 5, rowIdx * 5 + 5)
    );
  }, [candidate.modifications, candidate.sequence]);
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
      <div className="lead-opt-result-card-head">
        <strong>#{candidate.rank}</strong>
        <span className="muted small">Gen {candidate.generation !== null ? candidate.generation : '-'}</span>
      </div>
      <div className="lead-opt-result-card-media peptide-result-card-media">
        <span className="peptide-ligand-preview-track peptide-ligand-preview-track--card">
          {sequenceRows.length > 0 ? (
            sequenceRows.map((rowTokens, rowIdx) => (
              <span className="peptide-ligand-preview-row peptide-ligand-preview-row--card" key={`${candidate.id}-card-row-${rowIdx}`}>
                {rowTokens.map((token, idx) => {
                  const residueIdx = rowIdx * 5 + idx;
                  const residuePlddt = candidate.residuePlddts[residueIdx] ?? null;
                  const residueTone = toneForPlddtValue(residuePlddt);
                  const isModified = Boolean(token.modifiedLabel);
                  const title = isModified
                    ? `#${residueIdx + 1} ${token.residue} -> ${token.modifiedLabel} | pLDDT ${residuePlddt === null ? '-' : residuePlddt.toFixed(1)}`
                    : `#${residueIdx + 1} ${token.residue} | pLDDT ${residuePlddt === null ? '-' : residuePlddt.toFixed(1)}`;
                  return (
                    <span className="peptide-ligand-preview-node-wrap" key={`${candidate.id}-card-${residueIdx}`}>
                      {idx > 0 ? (
                        <span className={`peptide-ligand-preview-link tone-${residueTone}`} aria-hidden="true" />
                      ) : null}
                      <span
                        className={`peptide-ligand-preview-node peptide-ligand-preview-node--card tone-${residueTone}${isModified ? ' is-modified' : ''}`}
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
      </div>
      <div className="lead-opt-card-metric-strip peptide-card-metric-strip">
        <span className={`lead-opt-card-pill conf-tone-${scoreTone}`}>
          <span className="lead-opt-card-pill-key">Score</span>
          <strong>{formatScore(candidate.score)}</strong>
        </span>
        <span className={`lead-opt-card-pill conf-tone-${plddtTone}`}>
          <span className="lead-opt-card-pill-key">pLDDT</span>
          <strong>{formatPlddt(candidate.plddt)}</strong>
        </span>
        <span className={`lead-opt-card-pill conf-tone-${iptmTone}`}>
          <span className="lead-opt-card-pill-key">ipTM</span>
          <strong>{formatInterfaceMetric(candidate.iptm)}</strong>
        </span>
        {isIpsaeVisible ? (
          <span className={`lead-opt-card-pill conf-tone-${ipsaeTone}`}>
            <span className="lead-opt-card-pill-key">ipSAE</span>
            <strong>{formatInterfaceMetric(candidate.ipsae)}</strong>
          </span>
        ) : null}
        {candidate.peptideBalance !== null ? (
          <>
            <span className="lead-opt-card-pill" title={BALANCE_DESCRIPTION}>
              <span className="lead-opt-card-pill-key">Balance</span>
              <strong>{candidate.peptideBalance.toFixed(2)}</strong>
            </span>
            <span className="lead-opt-card-pill peptide-solubility" title={candidate.solubility.detail}>
              <span className="lead-opt-card-pill-key">Solubility</span>
              <strong aria-label={candidate.solubility.detail}>{candidate.solubility.label}</strong>
              {candidate.solubility.context && <small>{candidate.solubility.context}</small>}
            </span>
          </>
        ) : null}
        {candidate.oralScore !== null ? (
          <span className={`lead-opt-card-pill conf-tone-${oralTone}`}>
            <span className="lead-opt-card-pill-key">Oral</span>
            <strong>{formatInterfaceMetric(candidate.oralScore)}</strong>
            {candidate.paretoRank === 1 ? <span className="peptide-pareto-tag">Front</span> : null}
          </span>
        ) : null}
      </div>
    </article>
  );
});
