import { readFiniteNumber, readObjectPath } from '../pages/projectTasks/recordReaders';

export function normalizeChainToken(value: string): string {
  return String(value || '').trim().toUpperCase();
}

export function isNumericChainToken(value: string): boolean {
  return /^\d+$/.test(String(value || '').trim());
}

export function normalizeProbabilityValue(value: number | null): number | null {
  if (value === null || !Number.isFinite(value)) return null;
  if (value > 1 && value <= 100) return value / 100;
  return value;
}

export function chainTokenEquals(a: string, b: string): boolean {
  const left = normalizeChainToken(a);
  const right = normalizeChainToken(b);
  if (!left || !right) return false;
  if (left === right) return true;
  const compactLeft = left.replace(/[^A-Z0-9]/g, '');
  const compactRight = right.replace(/[^A-Z0-9]/g, '');
  if (compactLeft && compactRight && compactLeft === compactRight) return true;
  const leftTokens = left.split(/[^A-Z0-9]+/).filter(Boolean);
  if (leftTokens.includes(right) || (compactRight && leftTokens.includes(compactRight))) {
    return true;
  }
  if (compactLeft && compactRight) {
    if (compactLeft.startsWith(compactRight) || compactLeft.endsWith(compactRight)) {
      return true;
    }
    if (compactRight.startsWith(compactLeft) || compactRight.endsWith(compactLeft)) {
      return true;
    }
  }
  return false;
}

export function readPairValueFromNestedMap(
  mapValue: unknown,
  chainA: string,
  chainB: string
): number | null {
  if (!mapValue || typeof mapValue !== 'object' || Array.isArray(mapValue)) return null;
  const byChain = mapValue as Record<string, unknown>;
  const rowA =
    byChain[chainA] && typeof byChain[chainA] === 'object' && !Array.isArray(byChain[chainA])
      ? (byChain[chainA] as Record<string, unknown>)
      : (() => {
          for (const [key, value] of Object.entries(byChain)) {
            if (!chainTokenEquals(key, chainA) && !chainTokenEquals(chainA, key)) continue;
            if (value && typeof value === 'object' && !Array.isArray(value)) {
              return value as Record<string, unknown>;
            }
          }
          return null;
        })();
  if (!rowA) return null;
  const directValue = rowA[chainB];
  if (directValue !== undefined) {
    return normalizeProbabilityValue(readFiniteNumber(directValue));
  }
  for (const [key, value] of Object.entries(rowA)) {
    if (!chainTokenEquals(key, chainB) && !chainTokenEquals(chainB, key)) continue;
    return normalizeProbabilityValue(readFiniteNumber(value));
  }
  return null;
}

function chooseDirectionalValue(
  ligandToTarget: number | null,
  targetToLigand: number | null,
  preferred: number | null
): number | null {
  if (ligandToTarget !== null && targetToLigand !== null && preferred !== null) {
    const ligandDelta = Math.abs(ligandToTarget - preferred);
    const targetDelta = Math.abs(targetToLigand - preferred);
    return ligandDelta <= targetDelta ? ligandToTarget : targetToLigand;
  }
  return ligandToTarget ?? targetToLigand;
}

export function readPairValueFromNumericMap(
  mapValue: unknown,
  chainA: string,
  chainB: string,
  chainOrderHints: string[],
  preferredDirectionalIptm: number | null
): number | null {
  if (!mapValue || typeof mapValue !== 'object' || Array.isArray(mapValue)) return null;
  const byChain = mapValue as Record<string, unknown>;
  const keys = Object.keys(byChain).map((item) => String(item || '').trim()).filter(Boolean);
  if (keys.length === 0 || !keys.every((item) => isNumericChainToken(item))) return null;

  const idxA = chainOrderHints.findIndex((hint) => chainTokenEquals(hint, chainA) || chainTokenEquals(chainA, hint));
  const idxB = chainOrderHints.findIndex((hint) => chainTokenEquals(hint, chainB) || chainTokenEquals(chainB, hint));
  if (idxA >= 0 && idxB >= 0 && idxA !== idxB) {
    const ligandToTarget = readPairValueFromNestedMap(byChain, String(idxB), String(idxA));
    const targetToLigand = readPairValueFromNestedMap(byChain, String(idxA), String(idxB));
    const chosen = chooseDirectionalValue(ligandToTarget, targetToLigand, preferredDirectionalIptm);
    if (chosen !== null) return chosen;
  }

  if (keys.length === 2 && preferredDirectionalIptm !== null) {
    const [first, second] = keys.sort((a, b) => Number(a) - Number(b));
    const forward = readPairValueFromNestedMap(byChain, first, second);
    const backward = readPairValueFromNestedMap(byChain, second, first);
    return chooseDirectionalValue(forward, backward, preferredDirectionalIptm);
  }
  return null;
}

export function readPairValueFromAnyTwoKeyMap(
  mapValue: unknown,
  preferredDirectionalIptm: number | null
): number | null {
  if (!mapValue || typeof mapValue !== 'object' || Array.isArray(mapValue)) return null;
  if (preferredDirectionalIptm === null) return null;
  const byChain = mapValue as Record<string, unknown>;
  const keys = Object.keys(byChain).map((item) => String(item || '').trim()).filter(Boolean);
  if (keys.length !== 2) return null;
  const [first, second] = keys;
  const forward = readPairValueFromNestedMap(byChain, first, second);
  const backward = readPairValueFromNestedMap(byChain, second, first);
  return chooseDirectionalValue(forward, backward, preferredDirectionalIptm);
}

function readFirstFinite(data: Record<string, unknown>, paths: string[]): number | null {
  for (const path of paths) {
    const value = readFiniteNumber(readObjectPath(data, path));
    if (value !== null) return value;
  }
  return null;
}

export function readPairIptmForChains(
  confidence: Record<string, unknown> | null,
  chainA: string | null | undefined,
  chainB: string | null | undefined,
  fallbackChainIds: string[]
): number | null {
  if (!confidence || !chainA || !chainB) return null;
  const sameChain = chainTokenEquals(chainA, chainB);

  const chainIdsRaw = readObjectPath(confidence, 'chain_ids');
  const chainIds =
    Array.isArray(chainIdsRaw) && chainIdsRaw.every((value) => typeof value === 'string')
      ? (chainIdsRaw as string[])
      : fallbackChainIds;
  const preferredDirectionalIptm = normalizeProbabilityValue(
    readFirstFinite(confidence, ['ligand_iptm', 'iptm'])
  );

  const pairMap = readObjectPath(confidence, 'pair_chains_iptm');
  if (!sameChain) {
    const ligandToTarget = readPairValueFromNestedMap(pairMap, chainB, chainA);
    if (ligandToTarget !== null) return ligandToTarget;
    const targetToLigand = readPairValueFromNestedMap(pairMap, chainA, chainB);
    if (targetToLigand !== null) return targetToLigand;
  }
  const numericMapped = readPairValueFromNumericMap(pairMap, chainA, chainB, chainIds, preferredDirectionalIptm);
  if (numericMapped !== null) return numericMapped;
  const twoKeyMapped = readPairValueFromAnyTwoKeyMap(pairMap, preferredDirectionalIptm);
  if (twoKeyMapped !== null) return twoKeyMapped;

  const matrix = readObjectPath(confidence, 'chain_pair_iptm') ?? readObjectPath(confidence, 'chain_pair_iptm_global');
  if (!Array.isArray(matrix)) return null;

  const i = chainIds.findIndex((value) => chainTokenEquals(value, chainA) || chainTokenEquals(chainA, value));
  const j = chainIds.findIndex((value) => chainTokenEquals(value, chainB) || chainTokenEquals(chainB, value));
  if (i < 0 || j < 0 || i === j) return null;
  const rowI = matrix[i];
  const rowJ = matrix[j];
  const ligandToTarget = Array.isArray(rowJ) ? normalizeProbabilityValue(readFiniteNumber(rowJ[i])) : null;
  const targetToLigand = Array.isArray(rowI) ? normalizeProbabilityValue(readFiniteNumber(rowI[j])) : null;
  return chooseDirectionalValue(ligandToTarget, targetToLigand, preferredDirectionalIptm);
}

export function readChainMeanPlddtForChain(
  confidence: Record<string, unknown> | null,
  chainId: string | null | undefined
): number | null {
  if (!confidence || !chainId) return null;
  const map = readObjectPath(confidence, 'chain_mean_plddt');
  if (!map || typeof map !== 'object' || Array.isArray(map)) return null;
  const value = readFiniteNumber((map as Record<string, unknown>)[chainId]);
  if (value === null) return null;
  return value >= 0 && value <= 1 ? value * 100 : value;
}
