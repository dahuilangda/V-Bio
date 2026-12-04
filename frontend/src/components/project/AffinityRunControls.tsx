interface AffinityEngineSelectProps {
  value: string;
  onChange: (engine: string) => void;
  engines: ReadonlyArray<{ value: string; label: string }>;
  disabled?: boolean;
}

export function AffinityEngineSelect({ value, onChange, engines, disabled }: AffinityEngineSelectProps) {
  return (
    <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
      {engines.map((engine) => (
        <option key={engine.value} value={engine.value}>{engine.label}</option>
      ))}
    </select>
  );
}

export function parseSeedInput(value: string): number | null {
  return value === '' ? null : Math.max(0, Math.floor(Number(value) || 0));
}

interface AffinitySeedInputProps {
  value: number | null;
  onChange: (seed: number | null) => void;
  disabled?: boolean;
}

export function AffinitySeedInput({ value, onChange, disabled }: AffinitySeedInputProps) {
  return (
    <input
      type="number"
      min={0}
      value={value ?? ''}
      onChange={(event) => onChange(parseSeedInput(event.target.value))}
      disabled={disabled}
      placeholder="Default: 42"
    />
  );
}
