import { normalizeProbability } from '../projectTasks/taskDataCore';
import {
  normalizeChainToken,
  readChainMeanPlddtForChain,
  readPairIptmForChains
} from '../../utils/confidenceMetrics';

export { normalizeChainToken, readChainMeanPlddtForChain, readPairIptmForChains };
export type MetricTone = 'excellent' | 'good' | 'medium' | 'low' | 'neutral';
export type InterfaceMetricSource = 'ipsae' | 'iptm' | 'none';
export type InterfaceMetricKind = 'ligand_ipsae' | 'ipsae_dom' | 'interface_metric' | 'pair_iptm' | 'iptm' | 'none';

export interface PreferredInterfaceMetric {
  label: 'ipSAE' | 'ipTM';
  source: InterfaceMetricSource;
  kind: InterfaceMetricKind;
  value: number | null;
  tone: MetricTone;
  pairIptm: number | null;
  iptm: number | null;
  ipsaeDom: number | null;
  ligandIpsaeMax: number | null;
  interfaceMetric: number | null;
}

export function findProgressPercent(data: unknown): number | null {
  if (typeof data !== 'object' || data === null) return null;
  const obj = data as Record<string, unknown>;

  const directCandidates = ['progress', 'progress_percent', 'percent', 'percentage', 'pct', 'ratio'];
  for (const key of directCandidates) {
    const value = obj[key];
    if (typeof value === 'number' && Number.isFinite(value)) {
      // "percent"-named keys are always 0-100; bare progress/ratio may be 0-1
      // fractions, which only the <= 1 heuristic can distinguish.
      const scaleAmbiguous = key === 'progress' || key === 'ratio';
      const normalized = scaleAmbiguous && value <= 1 ? value * 100 : value;
      if (normalized >= 0 && normalized <= 100) {
        return normalized;
      }
    }
  }

  // the worker publishes progress as a nested object; recurse into it too
  const nestedCandidates = ['tracker', 'meta', 'details', 'info', 'progress'];
  for (const key of nestedCandidates) {
    const nested = obj[key];
    const nestedPercent = findProgressPercent(nested);
    if (nestedPercent !== null) return nestedPercent;
  }

  const ratioCandidates: Array<[string, string]> = [
    ['current', 'total'],
    ['current_generation', 'total_generations'],
    ['completed_tasks', 'total_tasks']
  ];
  for (const [currentKey, totalKey] of ratioCandidates) {
    const current = obj[currentKey];
    const total = obj[totalKey];
    if (typeof current === 'number' && typeof total === 'number' && total > 0) {
      return Math.min(100, Math.max(0, (current / total) * 100));
    }
  }

  return null;
}

export function readObjectPath(data: Record<string, unknown>, path: string): unknown {
  let current: unknown = data;
  for (const segment of path.split('.')) {
    if (!current || typeof current !== 'object') return undefined;
    current = (current as Record<string, unknown>)[segment];
  }
  return current;
}

export function readFirstFiniteMetric(data: Record<string, unknown>, paths: string[]): number | null {
  for (const path of paths) {
    const value = readObjectPath(data, path);
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value;
    }
  }
  return null;
}

export function readFirstNonEmptyStringMetric(data: Record<string, unknown> | null, paths: string[]): string {
  if (!data) return '';
  for (const path of paths) {
    const value = readObjectPath(data, path);
    if (typeof value === 'string' && value.trim()) {
      return value.trim();
    }
  }
  return '';
}

export function readStringListMetric(data: Record<string, unknown> | null, paths: string[]): string[] {
  if (!data) return [];
  for (const path of paths) {
    const value = readObjectPath(data, path);
    if (!Array.isArray(value)) continue;
    const rows = value
      .filter((item): item is string => typeof item === 'string')
      .map((item) => item.trim())
      .filter(Boolean);
    if (rows.length > 0) return rows;
  }
  return [];
}

export function readLigandSmilesFromMap(data: Record<string, unknown> | null, preferredLigandChainId: string | null): string {
  if (!data) return '';
  const mapCandidates: unknown[] = [
    readObjectPath(data, 'ligand_smiles_map'),
    readObjectPath(data, 'ligand.smiles_map'),
    readObjectPath(data, 'ligand.smilesMap')
  ];
  const preferredChain = String(preferredLigandChainId || '').trim().toUpperCase();

  for (const mapValue of mapCandidates) {
    if (!mapValue || typeof mapValue !== 'object' || Array.isArray(mapValue)) continue;
    const entries = Object.entries(mapValue as Record<string, unknown>)
      .map(([key, value]) => {
        if (typeof value !== 'string') return null;
        const normalizedValue = value.trim();
        if (!normalizedValue) return null;
        return {
          key: String(key || '').trim(),
          value: normalizedValue
        };
      })
      .filter((item): item is { key: string; value: string } => item !== null);
    if (entries.length === 0) continue;

    if (preferredChain) {
      for (const entry of entries) {
        const key = entry.key.toUpperCase();
        const keyChain = key.includes(':') ? key.slice(0, key.indexOf(':')).trim() : key;
        if (keyChain === preferredChain) {
          return entry.value;
        }
      }
    }

    if (entries.length === 1) {
      return entries[0].value;
    }
  }

  return '';
}

export function splitChainTokens(value: string): string[] {
  return String(value || '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export function readProbabilityMetric(data: Record<string, unknown> | null, paths: string[]): number | null {
  if (!data) return null;
  return normalizeProbability(readFirstFiniteMetric(data, paths));
}

export function readIpsaeDomMetric(confidence: Record<string, unknown> | null): number | null {
  return readProbabilityMetric(confidence, ['ipsae_dom', 'ipsaeDom']);
}

export function readLigandIpsaeMaxMetric(confidence: Record<string, unknown> | null): number | null {
  return readProbabilityMetric(confidence, ['ligand_ipsae_max', 'ligandIpsaeMax']);
}

export function readInterfaceMetricIpsaeChannel(confidence: Record<string, unknown> | null): number | null {
  if (!confidence) return null;
  const source = readFirstNonEmptyStringMetric(confidence, ['interface_metric_source', 'interfaceMetricSource']).toLowerCase();
  const label = readFirstNonEmptyStringMetric(confidence, ['interface_metric_label', 'interfaceMetricLabel']).toLowerCase();
  if (source !== 'ipsae' && label !== 'ipsae') return null;
  return readProbabilityMetric(confidence, ['interface_metric', 'interface_metric_value', 'interfaceMetricValue']);
}

export function readFiniteMetricSeries(data: Record<string, unknown>, paths: string[]): number[] {
  const values: number[] = [];
  for (const path of paths) {
    const value = readObjectPath(data, path);
    if (typeof value === 'number' && Number.isFinite(value)) values.push(value);
  }
  return values;
}

export function toneForPlddt(value: number | null): MetricTone {
  if (value === null) return 'neutral';
  const normalized = value <= 1 ? value * 100 : value;
  if (normalized >= 90) return 'excellent';
  if (normalized >= 70) return 'good';
  if (normalized >= 50) return 'medium';
  return 'low';
}

export function toneForProbability(value: number | null): MetricTone {
  if (value === null) return 'neutral';
  const normalized = value <= 1 ? value * 100 : value;
  if (normalized >= 90) return 'excellent';
  if (normalized >= 70) return 'good';
  if (normalized >= 50) return 'medium';
  return 'low';
}

export function toneForIptm(value: number | null): MetricTone {
  if (value === null) return 'neutral';
  const normalized = value <= 1 ? value : value / 100;
  if (normalized >= 0.8) return 'excellent';
  if (normalized >= 0.6) return 'good';
  if (normalized >= 0.4) return 'medium';
  return 'low';
}

export function toneForIc50(value: number | null): MetricTone {
  if (value === null) return 'neutral';
  if (value <= 0.1) return 'excellent';
  if (value <= 1) return 'good';
  if (value <= 10) return 'medium';
  return 'low';
}

export function resolvePreferredInterfaceMetricFromValues(params: {
  pairIptm: number | null;
  iptm: number | null;
  ipsaeDom: number | null;
  ligandIpsaeMax: number | null;
  interfaceMetric?: number | null;
}): PreferredInterfaceMetric {
  const { pairIptm, iptm, ipsaeDom, ligandIpsaeMax } = params;
  const interfaceMetric = params.interfaceMetric ?? null;

  if (ligandIpsaeMax !== null) {
    return {
      label: 'ipSAE',
      source: 'ipsae',
      kind: 'ligand_ipsae',
      value: ligandIpsaeMax,
      tone: toneForProbability(ligandIpsaeMax),
      pairIptm,
      iptm,
      ipsaeDom,
      ligandIpsaeMax,
      interfaceMetric
    };
  }

  if (ipsaeDom !== null) {
    return {
      label: 'ipSAE',
      source: 'ipsae',
      kind: 'ipsae_dom',
      value: ipsaeDom,
      tone: toneForProbability(ipsaeDom),
      pairIptm,
      iptm,
      ipsaeDom,
      ligandIpsaeMax,
      interfaceMetric
    };
  }

  if (interfaceMetric !== null) {
    return {
      label: 'ipSAE',
      source: 'ipsae',
      kind: 'interface_metric',
      value: interfaceMetric,
      tone: toneForProbability(interfaceMetric),
      pairIptm,
      iptm,
      ipsaeDom,
      ligandIpsaeMax,
      interfaceMetric
    };
  }

  const preferredIptm = pairIptm ?? iptm;
  if (preferredIptm !== null) {
    return {
      label: 'ipTM',
      source: 'iptm',
      kind: pairIptm !== null ? 'pair_iptm' : 'iptm',
      value: preferredIptm,
      tone: toneForIptm(preferredIptm),
      pairIptm,
      iptm,
      ipsaeDom,
      ligandIpsaeMax,
      interfaceMetric
    };
  }

  return {
    label: 'ipSAE',
    source: 'none',
    kind: 'none',
    value: null,
    tone: 'neutral',
    pairIptm,
    iptm,
    ipsaeDom,
    ligandIpsaeMax,
    interfaceMetric
  };
}

export function resolvePreferredInterfaceMetric(
  confidence: Record<string, unknown> | null,
  chainA: string | null,
  chainB: string | null,
  fallbackChainIds: string[]
): PreferredInterfaceMetric {
  const pairIptm = readPairIptmForChains(confidence, chainA, chainB, fallbackChainIds);
  const iptm = confidence
    ? readProbabilityMetric(confidence, ['iptm', 'ligand_iptm', 'protein_iptm'])
    : null;
  const ipsaeDom = readIpsaeDomMetric(confidence);
  const ligandIpsaeMax = readLigandIpsaeMaxMetric(confidence);
  const interfaceMetric = readInterfaceMetricIpsaeChannel(confidence);
  return resolvePreferredInterfaceMetricFromValues({
    pairIptm,
    iptm,
    ipsaeDom,
    ligandIpsaeMax,
    interfaceMetric
  });
}

export function mean(values: number[]): number {
  if (values.length === 0) return Number.NaN;
  return values.reduce((acc, value) => acc + value, 0) / values.length;
}

export function normalizePlddtValue(value: number): number {
  if (!Number.isFinite(value)) return 0;
  const normalized = value >= 0 && value <= 1 ? value * 100 : value;
  return Math.max(0, Math.min(100, normalized));
}

export function std(values: number[]): number {
  if (values.length <= 1) return 0;
  const m = mean(values);
  const variance = values.reduce((acc, value) => acc + (value - m) ** 2, 0) / values.length;
  return Math.sqrt(Math.max(0, variance));
}
