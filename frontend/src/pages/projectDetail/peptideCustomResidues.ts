import type { CustomCcdMoleculeInput, CustomResidueBackbone, ProjectInputConfig } from '../../types/models';

export const CUSTOM_RESIDUE_SCAFFOLD_SMILES = 'N[C@@H](C)C(=O)O';

export interface NormalizedCustomResidueDefinition {
  ccd: string;
  smiles: string;
  baseResidue?: string;
  label?: string;
  backbone?: CustomResidueBackbone;
  cTerminalAmidated?: boolean;
}

export function normalizeCustomResidueCode(value: unknown): string {
  return String(value || '').replace(/[^A-Za-z0-9_-]/g, '').toUpperCase().slice(0, 12);
}

const BACKBONE_SLOTS = ['n', 'ca', 'c', 'o', 'oxt'] as const;
export function normalizeCustomResidueBackbone(value: unknown): CustomResidueBackbone | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const backbone = {} as CustomResidueBackbone;
  for (const slot of BACKBONE_SLOTS) {
    const num = Number(raw[slot]);
    if (!Number.isFinite(num) || num < 0 || Math.floor(num) !== num) return null;
    backbone[slot] = num;
  }
  return backbone;
}

export function enrichPeptideResiduePoolFromLibrary(
  options: ProjectInputConfig['options'],
  library: CustomCcdMoleculeInput[]
): ProjectInputConfig['options'] {
  const pool = options.peptideResiduePool;
  if (!Array.isArray(pool) || pool.length === 0) return options;
  const libraryByCode = new Map<string, CustomCcdMoleculeInput>();
  for (const item of library) {
    const code = normalizeCustomResidueCode(item.ccd);
    if (code && String(item.smiles || '').trim()) libraryByCode.set(code, item);
  }
  if (libraryByCode.size === 0) return options;
  let changed = false;
  const nextPool = pool.map((entry) => {
    if (entry.kind !== 'custom' || String(entry.smiles || '').trim()) return entry;
    const lib = libraryByCode.get(normalizeCustomResidueCode(entry.code));
    if (!lib) return entry;
    changed = true;
    return { ...entry, smiles: lib.smiles, baseResidue: lib.baseResidue, label: lib.label, backbone: lib.backbone, cTerminalAmidated: lib.cTerminalAmidated };
  });
  if (!changed) return options;
  return { ...options, peptideResiduePool: nextPool };
}

export function selectedCustomResidueDefinitions(
  options: ProjectInputConfig['options']
): NormalizedCustomResidueDefinition[] {
  const seen = new Set<string>();
  const definitions: NormalizedCustomResidueDefinition[] = [];
  const fixed = (options.peptideFixedModifications || []).flatMap(({ ccd, custom }) =>
    custom?.ccd === ccd ? [{ ...custom, code: ccd, kind: 'custom' as const }] : []
  );
  for (const item of [...(options.peptideResiduePool || []), ...fixed]) {
    if (item.kind !== 'custom') continue;
    const ccd = normalizeCustomResidueCode(item.code);
    const smiles = String(item.smiles || '').trim();
    if (!ccd || !smiles || seen.has(ccd)) continue;
    seen.add(ccd);
    definitions.push({
      ccd,
      smiles,
      baseResidue: String(item.baseResidue || '').trim().toUpperCase().slice(0, 1) || undefined,
      label: String(item.label || '').trim().slice(0, 80) || undefined,
      backbone: normalizeCustomResidueBackbone(item.backbone) || undefined,
      cTerminalAmidated: Boolean(item.cTerminalAmidated) || undefined
    });
  }
  return definitions;
}
