export function readObjectPath(data: Record<string, unknown>, path: string): unknown {
  let current: unknown = data;
  for (const key of path.split('.')) {
    if (!current || typeof current !== 'object' || Array.isArray(current)) return undefined;
    current = (current as Record<string, unknown>)[key];
  }
  return current;
}

export function readFiniteNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value.trim());
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

export function readFiniteNumberSeries(value: unknown): number[] {
  if (Array.isArray(value)) {
    return value
      .map((item) => readFiniteNumber(item))
      .filter((item): item is number => item !== null);
  }
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const obj = value as Record<string, unknown>;
    const scalarEntries = Object.entries(obj)
      .map(([key, item]) => ({
        key,
        keyNumber: Number(key),
        value: readFiniteNumber(item)
      }))
      .filter((entry) => entry.value !== null);
    const numericKeyEntries = scalarEntries.filter((entry) => Number.isFinite(entry.keyNumber));
    if (numericKeyEntries.length >= 3 && numericKeyEntries.length >= Math.floor(scalarEntries.length * 0.6)) {
      numericKeyEntries.sort((a, b) => a.keyNumber - b.keyNumber);
      return numericKeyEntries.map((entry) => entry.value as number);
    }
    const nested = [
      obj.values,
      obj.value,
      obj.plddt,
      obj.plddts,
      obj.residue_plddt,
      obj.residue_plddts,
      obj.per_residue_plddt,
      obj.per_residue_confidence,
      obj.binder_residue_plddt,
      obj.binder_residue_plddts,
      obj.binder_plddt_per_residue,
      obj.plddt_per_residue,
      obj.plddt_by_residue,
      obj.aa_plddt,
      obj.aa_plddts,
      obj.ligand_residue_plddt,
      obj.ligand_residue_plddts,
      obj.token_plddt,
      obj.token_plddts,
      obj.scores
    ];
    for (const item of nested) {
      if (Array.isArray(item)) {
        const parsed = readFiniteNumberSeries(item);
        if (parsed.length > 0) return parsed;
      }
    }
  }
  return [];
}
