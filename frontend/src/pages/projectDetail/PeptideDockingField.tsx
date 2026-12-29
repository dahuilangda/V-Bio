import { Field } from '../../components/common/Field';
import type { PeptideDockingMode } from '../../types/models';

const hints = {
  fixed: 'Keep the mirrored receptor fixed.',
  fit: 'The receptor can move. D-peptide chirality stays fixed.'
};

interface Props {
  value: PeptideDockingMode;
  onChange: (mode: PeptideDockingMode) => void;
  disabled?: boolean;
}

export function PeptideDockingField({ value, onChange, disabled }: Props) {
  return (
    <Field label="Docking" hint={hints[value]} hintAlign="end">
      <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value as PeptideDockingMode)}>
        <option value="fixed">Fixed</option>
        <option value="fit">Fit</option>
      </select>
    </Field>
  );
}
