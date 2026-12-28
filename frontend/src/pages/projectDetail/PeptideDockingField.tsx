import { Field } from '../../components/common/Field';
import type { PeptideDockingMode } from '../../types/models';

const hints = {
  fixed: 'Mirror the target and keep it rigid during diffusion.',
  d_target_template: 'Use the mirrored target in every Pairformer cycle and keep it rigid during diffusion.',
  induced_fit: 'Dock a D-peptide on the native target. Nearby side chains can rotate while the backbone stays fixed.'
};

interface Props {
  value: PeptideDockingMode;
  onChange: (mode: PeptideDockingMode) => void;
  disabled?: boolean;
}

export function PeptideDockingField({ value, onChange, disabled }: Props) {
  return (
    <Field label="Receptor" hint={hints[value]} hintAlign="end">
      <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value as PeptideDockingMode)}>
        <option value="fixed">Fixed</option>
        <option value="d_target_template">Fixed with template</option>
        <option value="induced_fit">Induced fit</option>
      </select>
    </Field>
  );
}
