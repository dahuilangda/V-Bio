import type { PredictionConstraint } from '../../types/models';
import { PocketSequencePicker } from './PocketSequencePicker';
import { pocketPositions } from './predictionPocketConstraints';

export interface PredictionPocketProps {
  target: string;
  binder: string | null;
  constraints: PredictionConstraint[];
  sequence: string;
  disabled: boolean;
  onToggle: (position: number) => void;
}

export function PredictionPocket({ target, binder, constraints, sequence, disabled, onToggle }: PredictionPocketProps) {
  const positions = pocketPositions(constraints, target, binder);
  return (
    <details key={target + ':' + binder} className="peptide-pocket-field peptide-pocket-field-component">
      <summary className="peptide-pocket-toggle">
        <span className="peptide-pocket-title">{positions.length ? 'Binding pocket' : '＋ Add pocket'}</span>
        <span className="peptide-pocket-summary">
          {binder ? `Target ${target} · Ligand ${binder}${positions.length ? ' · ' + positions.length + ' selected' : ''}` : 'Choose a ligand in Binding'}
        </span>
      </summary>
      {binder && (
        <div className="peptide-pocket-sequence">
          <PocketSequencePicker sequence={sequence} selectedPositions={positions} isDisabled={disabled} onToggle={onToggle} />
        </div>
      )}
    </details>
  );
}
