import type { ReactNode } from 'react';
import { InfoTip } from './InfoTip';

interface FieldProps {
  label: ReactNode;
  hint?: string;
  hintAlign?: 'center' | 'start' | 'end';
  children: ReactNode;
}

export function Field({ label, hint, hintAlign = 'start', children }: FieldProps) {
  return (
    <label className="field">
      <span>
        {label}
        {hint ? <InfoTip text={hint} align={hintAlign} /> : null}
      </span>
      {children}
    </label>
  );
}
