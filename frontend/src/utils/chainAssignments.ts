import type { InputComponent, MoleculeType } from '../types/models';

const CHAIN_POOL = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';

export interface ChainInfo {
  id: string;
  type: MoleculeType;
  componentId: string;
  componentIndex: number;
  copyIndex: number;
  residueCount: number;
}

export function chainIdAt(index: number): string {
  if (index < CHAIN_POOL.length) return CHAIN_POOL[index];
  return `CHAIN_${index + 1}`;
}

export function assignChainIdsForComponents(components: InputComponent[]): string[][] {
  let cursor = 0;
  return components.map((comp) => {
    const copies = Math.max(1, Number(comp.numCopies || 1));
    const ids: string[] = [];
    for (let i = 0; i < copies; i += 1) {
      ids.push(chainIdAt(cursor));
      cursor += 1;
    }
    return ids;
  });
}

export function resolveComponentChains(components: InputComponent[], ids: string[], series: unknown): string[][] {
  const assigned = assignChainIdsForComponents(components);
  if (!series || typeof series !== 'object' || Array.isArray(series)) return assigned;
  const byChain = series as Record<string, unknown>;
  const labels = ids.length ? ids : Object.keys(byChain);
  if (labels.length !== assigned.flat().length || new Set(labels).size !== labels.length) return assigned;
  const unused = labels.filter((label) => !assigned.flat().includes(label));
  if (!unused.length) return assigned;
  const mapped = assigned.map((group, i) => group.map((chain) => {
    if (labels.includes(chain) || components[i].type !== 'protein') return chain;
    const length = components[i].sequence.replace(/\s+/g, '').length;
    const matches = unused.filter((label) => Array.isArray(byChain[label]) && byChain[label].length === length);
    return matches.length === 1 ? matches[0] : chain;
  }));
  const resolved = mapped.flat();
  return labels.every((label) => resolved.includes(label)) ? mapped : assigned;
}

export function buildChainInfos(components: InputComponent[], assignments = assignChainIdsForComponents(components)): ChainInfo[] {
  const infos: ChainInfo[] = [];

  components.forEach((comp, compIndex) => {
    if (!comp.sequence.trim()) return;
    const chainIds = assignments[compIndex] || [];
    const residueCount = comp.type === 'ligand' ? 1 : comp.sequence.replace(/\s+/g, '').length;
    chainIds.forEach((id, copyIndex) => {
      infos.push({
        id,
        type: comp.type,
        componentId: comp.id,
        componentIndex: compIndex,
        copyIndex,
        residueCount
      });
    });
  });

  return infos;
}
