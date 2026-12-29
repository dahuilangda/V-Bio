import { dockingModeReasons } from '../../utils/dockingEngine';
import { Field } from '../../components/common/Field';
import type { PeptideDockingMode, Protenix2DockMode } from '../../types/models';

interface Props {
  value: PeptideDockingMode;
  onChange: (mode: PeptideDockingMode) => void;
  chirality?: 'l' | 'd';
  disabled?: boolean;
}

export function PeptideDockingField({ value, onChange, chirality = 'd', disabled }: Props) {
  const hint = chirality === 'l' ? 'Keep the receptor fixed. Fit requires D-peptide design.'
    : value === 'fit' ? 'The receptor can move. D-peptide chirality stays fixed.' : 'Keep the mirrored receptor fixed.';
  return (
    <Field label="Docking" hint={hint} hintAlign="end">
      <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value as PeptideDockingMode)}>
        <option value="fixed">Fixed</option>
        <option value="fit" disabled={chirality !== 'd'}>{chirality === 'd' ? 'Fit' : 'Fit — D-peptides only'}</option>
      </select>
    </Field>
  );
}

interface PredictionProps {
  value: Protenix2DockMode;
  onChange?: (mode: Protenix2DockMode) => void;
  chainCount: number;
  templateCount: number;
  hasPocket: boolean;
  disabled: boolean;
}

export function PredictionDockingField({ value, onChange, chainCount, templateCount, hasPocket, disabled }: PredictionProps) {
  const reasons = dockingModeReasons(chainCount, templateCount, hasPocket);
  const hints = {
    fixed: 'Dock a peptide against a fixed receptor. Pocket constraints are optional.',
    fit: 'Dock a D-peptide against a flexible L-receptor. Pocket constraints are optional.',
    score: 'Score the uploaded pose without moving the chains. All files must share the same coordinate frame.'
  };
  const reason = reasons[value];
  return (
    <Field label="Mode" hint={hints[value]}>
      <select value={value} disabled={disabled} onChange={(event) => onChange?.(event.target.value as Protenix2DockMode)}>
        {(['fixed', 'fit', 'score'] as const).map((mode) => {
          const label = { fixed: 'Fixed', fit: 'Fit — D-peptide', score: 'Score' }[mode];
          return (
            <option key={mode} value={mode} disabled={!!reasons[mode]}>
              {reasons[mode] ? label + ' — ' + reasons[mode] : label}
            </option>
          );
        })}
      </select>
      {reason && <span className="field-error">To use {value}, {reason}.</span>}
      {value === 'score' && !reason && <small>Use chains from the same pose. Coordinates are scored as uploaded.</small>}
    </Field>
  );
}
