import { aminoAcidOptionLabel } from '../../utils/peptidePocket';

export function PocketSequencePicker({
  sequence,
  selectedPositions,
  isDisabled,
  onToggle
}: {
  sequence: string;
  selectedPositions: number[];
  isDisabled: boolean;
  onToggle: (position: number) => void;
}) {
  const letters = String(sequence || '').replace(/\s+/g, '').toUpperCase().split('');

  if (letters.length === 0) {
    return <div className="muted small">Add a target protein first.</div>;
  }

  return (
    <div className="peptide-pocket-sequence-picker">
      <div className="peptide-pocket-sequence-add">
        <select
          value=""
          disabled={isDisabled}
          aria-label="Add pocket residue"
          title="Add a target-sequence amino acid to the pocket"
          onChange={(event) => {
            const position = Number.parseInt(event.target.value, 10);
            if (Number.isFinite(position) && !selectedPositions.includes(position)) onToggle(position);
          }}
        >
          <option value="">Add residue…</option>
          {letters.map((letter, index) => {
            const position = index + 1;
            return (
              <option key={`peptide-pocket-option-${position}`} value={position} disabled={selectedPositions.includes(position)}>
                {aminoAcidOptionLabel(position, letter)}
              </option>
            );
          })}
        </select>
      </div>
      {selectedPositions.length > 0 ? (
        <div className="peptide-pocket-chips" role="list" aria-label="Selected pocket residues">
          {selectedPositions.map((position) => (
            <button
              key={`peptide-pocket-chip-${position}`}
              type="button"
              role="listitem"
              className="peptide-pocket-chip"
              disabled={isDisabled}
              onClick={() => onToggle(position)}
              title={`Remove pocket residue ${position}`}
            >
              {aminoAcidOptionLabel(position, letters[position - 1] || '?')}
              <span aria-hidden="true">×</span>
            </button>
          ))}
        </div>
      ) : (
        <div className="muted small">No pocket selected. Using the whole target surface.</div>
      )}
      <div className="peptide-pocket-rail" role="list" aria-label="Target sequence pocket residues">
        {letters.map((letter, index) => {
          const position = index + 1;
          const selected = selectedPositions.includes(position);
          return (
            <button
              key={`peptide-pocket-pos-${position}`}
              type="button"
              role="listitem"
              className={`peptide-mask-dot ${selected ? 'fixed' : ''}`}
              onClick={() => onToggle(position)}
              disabled={isDisabled}
              aria-pressed={selected}
              title={selected ? `Remove pocket residue ${position} (${letter})` : `Add pocket residue ${position} (${letter})`}
            >
              <span>{position}</span>
              <strong>{letter}</strong>
            </button>
          );
        })}
      </div>
    </div>
  );
}
