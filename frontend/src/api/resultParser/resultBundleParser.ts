import type JSZip from 'jszip';
import type { ParsedResultBundle } from '../../types/models';
import { ensureCifHasMaQaMetricLocal, ensureStructureConfidenceColoringData } from './cifConfidenceColoring';
import {
  POLYMER_COMP_IDS,
  WATER_COMP_IDS,
  cifResidueKey,
  collectCifPolymerResidueKeys,
  hasNonEmptyResiduePlddtByChain,
  isHydrogenLikeElement,
  normalizeChainToken,
  parseJsonObject,
  selectByChainHints,
  tokenizeCifRow
} from './resultBundleHelpers';
import {
  asString,
  toFiniteNumber
} from '../../pages/projectTasks/recordReaders';
import { stripCifTokenQuotes } from '../../utils/structureParser';
import {
  firstNonEmptyTextByKeys,
  getBaseName,
  readFirstObjectArrayPath,
  readFiniteNumberLoose,
  readObjectPathLoose
} from './parserPrimitives';
import {
  compactConfidenceForStorage,
  PEPTIDE_CANDIDATE_MODIFICATION_KEYS,
  PEPTIDE_CANDIDATE_RESIDUE_PATH_ALIASES
} from './peptideCandidateStorage';

function normalizeProbability(value: number | null): number | null {
  if (value === null || !Number.isFinite(value)) return null;
  if (value > 1 && value <= 100) return value / 100;
  return value;
}

function readPreferredInterfaceMetric(payload: Record<string, unknown> | null): {
  value: number | null;
  label: 'ipSAE' | 'ipTM';
  source: 'ipsae' | 'iptm' | 'none';
} {
  if (!payload) {
    return { value: null, label: 'ipSAE', source: 'none' };
  }
  const ligandIpsaeMax = normalizeProbability(typeof payload.ligand_ipsae_max === 'number' ? payload.ligand_ipsae_max : null);
  if (ligandIpsaeMax !== null) {
    return { value: ligandIpsaeMax, label: 'ipSAE', source: 'ipsae' };
  }
  const ipsaeDom = normalizeProbability(
    typeof payload.ipsae_dom === 'number' ? payload.ipsae_dom : typeof payload.ipsaeDom === 'number' ? payload.ipsaeDom : null
  );
  if (ipsaeDom !== null) {
    return { value: ipsaeDom, label: 'ipSAE', source: 'ipsae' };
  }
  const interfaceLabel = asString(payload.interface_metric_label || payload.interfaceMetricLabel).trim().toLowerCase();
  const interfaceSource = asString(payload.interface_metric_source || payload.interfaceMetricSource).trim().toLowerCase();
  const interfaceMetric = normalizeProbability(
    typeof payload.interface_metric === 'number'
      ? payload.interface_metric
      : typeof payload.interface_metric_value === 'number'
        ? payload.interface_metric_value
        : typeof payload.interfaceMetricValue === 'number'
          ? payload.interfaceMetricValue
          : null
  );
  if (interfaceMetric !== null && (interfaceLabel === 'ipsae' || interfaceSource === 'ipsae')) {
    return { value: interfaceMetric, label: 'ipSAE', source: 'ipsae' };
  }
  const iptm = normalizeProbability(typeof payload.iptm === 'number' ? payload.iptm : null);
  if (iptm !== null) {
    return { value: iptm, label: 'ipTM', source: 'iptm' };
  }
  return { value: null, label: 'ipSAE', source: 'none' };
}

function choosePreferredPath(candidates: string[]): string | null {
  if (!candidates.length) return null;
  return [...candidates].sort((a, b) => {
    const aSeed = a.toLowerCase().includes('seed-');
    const bSeed = b.toLowerCase().includes('seed-');
    if (aSeed !== bSeed) return aSeed ? 1 : -1;
    return a.length - b.length;
  })[0];
}

function chooseBestBoltzStructureFile(names: string[]): string | null {
  const candidates = names
    .filter((name) => /\.(cif|mmcif|pdb)$/i.test(name) && !name.toLowerCase().includes('af3/output/'))
    .map((name) => {
      const lower = name.toLowerCase();
      let score = 100;
      if (lower.endsWith('.cif')) score -= 5;
      if (lower.includes('model_0') || lower.includes('ranked_0')) score -= 20;
      else if (lower.includes('model_') || lower.includes('ranked_')) score -= 5;
      return { name, score };
    })
    .sort((a, b) => a.score - b.score || a.name.length - b.name.length);
  return candidates[0]?.name ?? null;
}

function boltzConfidenceHeuristicScore(path: string): number {
  const lower = path.toLowerCase();
  let score = 100;
  if (lower.includes('confidence_')) score -= 5;
  if (lower.includes('model_0') || lower.includes('ranked_0')) score -= 20;
  else if (lower.includes('model_') || lower.includes('ranked_')) score -= 5;
  return score;
}

function normalizeStructureNameToken(value: string): string {
  return value.trim().replace(/^\/+/, '').toLowerCase();
}

function findStructureFileByName(names: string[], preferredStructureName?: string): string | null {
  const token = normalizeStructureNameToken(asString(preferredStructureName));
  if (!token) return null;
  const basenameToken = normalizeStructureNameToken(getBaseName(token));
  const structureNames = names.filter((name) => /\.(cif|mmcif|pdb)$/i.test(name));
  return (
    structureNames.find((name) => normalizeStructureNameToken(name) === token) ||
    structureNames.find((name) => normalizeStructureNameToken(getBaseName(name)) === basenameToken) ||
    null
  );
}

function resolveBoltzStructureForConfidence(names: string[], confidencePath: string): string | null {
  const base = getBaseName(confidencePath);
  if (!base.toLowerCase().startsWith('confidence_') || !base.toLowerCase().endsWith('.json')) {
    return null;
  }
  const structureStem = base.slice('confidence_'.length, -'.json'.length);
  if (!structureStem.trim()) return null;

  const dir = confidencePath.includes('/') ? confidencePath.slice(0, confidencePath.lastIndexOf('/')) : '';
  const withDir = (file: string) => (dir ? `${dir}/${file}` : file);
  const candidates = [withDir(`${structureStem}.cif`), withDir(`${structureStem}.mmcif`), withDir(`${structureStem}.pdb`)];
  return candidates.find((candidate) => names.includes(candidate)) || null;
}

function resolveBoltzConfidenceForStructure(names: string[], structurePath: string | null): string | null {
  if (!structurePath) return null;
  const structureBase = getBaseName(structurePath);
  const dotIndex = structureBase.lastIndexOf('.');
  const structureStem = dotIndex > 0 ? structureBase.slice(0, dotIndex) : structureBase;
  if (!structureStem.trim()) return null;
  const structureDir = structurePath.includes('/') ? structurePath.slice(0, structurePath.lastIndexOf('/')) : '';
  const candidates = [
    structureDir ? `${structureDir}/confidence_${structureStem}.json` : `confidence_${structureStem}.json`,
    `confidence_${structureStem}.json`
  ];
  return candidates.find((candidate) => names.includes(candidate)) || null;
}

function resolveProtenixConfidenceForStructure(names: string[], structurePath: string | null): string | null {
  if (!structurePath) return null;
  const canonicalConfidence = 'protenix/output/confidence_protenix_model_0.json';
  if (names.includes(canonicalConfidence)) return canonicalConfidence;
  const structureBase = getBaseName(structurePath);
  const sampleMatch = /_sample_(\d+)\.(?:cif|mmcif|pdb)$/i.exec(structureBase);
  if (!sampleMatch) return null;
  const structureDir = structurePath.includes('/') ? structurePath.slice(0, structurePath.lastIndexOf('/')) : '';
  const sampleIndex = sampleMatch[1];
  const expectedSuffix = `_summary_confidence_sample_${sampleIndex}.json`;
  return (
    names.find((name) => {
      if (!name.toLowerCase().endsWith(expectedSuffix.toLowerCase())) return false;
      return !structureDir || name.startsWith(`${structureDir}/`);
    }) || null
  );
}

async function chooseBestBoltzStructureAndConfidence(
  zip: JSZip,
  names: string[]
): Promise<{ structureFile: string | null; confidenceFile: string | null }> {
  const confidenceCandidates = names.filter((name) => {
    const lower = name.toLowerCase();
    return lower.endsWith('.json') && lower.includes('confidence') && !lower.includes('af3/output/');
  });

  if (confidenceCandidates.length === 0) {
    return {
      structureFile: chooseBestBoltzStructureFile(names),
      confidenceFile: null
    };
  }

  const ligandMeanByStructure = new Map<string, Promise<number | null>>();
  const readLigandMeanForStructure = (structureFile: string | null): Promise<number | null> => {
    if (!structureFile) return Promise.resolve(null);
    const cached = ligandMeanByStructure.get(structureFile);
    if (cached) return cached;
    const pending = (async () => {
      const structureText = await zip.file(structureFile)?.async('text');
      if (!structureText) return null;
      const structureFormat: 'cif' | 'pdb' = getBaseName(structureFile).toLowerCase().endsWith('.pdb') ? 'pdb' : 'cif';
      const byChain = extractLigandAtomPlddtsByChainFromStructure(structureText, structureFormat);
      const values = Object.values(byChain)
        .flat()
        .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
      const avg = mean(values);
      return avg === null ? null : normalizePlddt(avg);
    })();
    ligandMeanByStructure.set(structureFile, pending);
    return pending;
  };

  const scoredCandidates = await Promise.all(
    confidenceCandidates.map(async (file) => {
      const payload = await readZipJson(zip, file);
      const matchedStructure = resolveBoltzStructureForConfidence(names, file);
      const ligandMeanFromPayload = payload ? toFiniteNumber(payload.ligand_mean_plddt) : null;
      const ligandMeanPlddt =
        ligandMeanFromPayload !== null
          ? normalizePlddt(ligandMeanFromPayload)
          : await readLigandMeanForStructure(matchedStructure);
      const preferredInterfaceMetric = readPreferredInterfaceMetric(payload);
      return {
        file,
        matchedStructure,
        ligandMeanPlddt,
        confidenceScore: payload ? toFiniteNumber(payload.confidence_score) : null,
        complexPlddt: payload ? toFiniteNumber(payload.complex_plddt) : null,
        iptm: payload ? toFiniteNumber(payload.iptm) : null,
        interfaceMetric: preferredInterfaceMetric.value,
        interfaceMetricSource: preferredInterfaceMetric.source,
        heuristicScore: boltzConfidenceHeuristicScore(file)
      };
    })
  );

  scoredCandidates.sort((a, b) => {
    const aHasLigandMean = a.ligandMeanPlddt !== null ? 1 : 0;
    const bHasLigandMean = b.ligandMeanPlddt !== null ? 1 : 0;
    if (aHasLigandMean !== bHasLigandMean) return bHasLigandMean - aHasLigandMean;
    if (a.ligandMeanPlddt !== null && b.ligandMeanPlddt !== null && a.ligandMeanPlddt !== b.ligandMeanPlddt) {
      return b.ligandMeanPlddt - a.ligandMeanPlddt;
    }

    const aHasConfidence = a.confidenceScore !== null ? 1 : 0;
    const bHasConfidence = b.confidenceScore !== null ? 1 : 0;
    if (aHasConfidence !== bHasConfidence) return bHasConfidence - aHasConfidence;
    if (a.confidenceScore !== null && b.confidenceScore !== null && a.confidenceScore !== b.confidenceScore) {
      return b.confidenceScore - a.confidenceScore;
    }

    const aHasPlddt = a.complexPlddt !== null ? 1 : 0;
    const bHasPlddt = b.complexPlddt !== null ? 1 : 0;
    if (aHasPlddt !== bHasPlddt) return bHasPlddt - aHasPlddt;
    if (a.complexPlddt !== null && b.complexPlddt !== null && a.complexPlddt !== b.complexPlddt) {
      return b.complexPlddt - a.complexPlddt;
    }

    const aHasInterfaceMetric = a.interfaceMetric !== null ? 1 : 0;
    const bHasInterfaceMetric = b.interfaceMetric !== null ? 1 : 0;
    if (aHasInterfaceMetric !== bHasInterfaceMetric) return bHasInterfaceMetric - aHasInterfaceMetric;
    if (a.interfaceMetric !== null && b.interfaceMetric !== null && a.interfaceMetric !== b.interfaceMetric) {
      return b.interfaceMetric - a.interfaceMetric;
    }

    if (a.heuristicScore !== b.heuristicScore) return a.heuristicScore - b.heuristicScore;
    return a.file.length - b.file.length;
  });

  const selectedConfidence = scoredCandidates[0]?.file || null;
  const matchedStructure = scoredCandidates[0]?.matchedStructure || null;
  return {
    structureFile: matchedStructure || chooseBestBoltzStructureFile(names),
    confidenceFile: selectedConfidence
  };
}

function chooseBestAf3StructureFile(names: string[]): string | null {
  const candidates = names
    .filter((name) => /\.(cif|mmcif|pdb)$/i.test(name) && name.toLowerCase().includes('af3/output/'))
    .map((name) => {
      const lower = name.toLowerCase();
      let score = 100;
      if (lower.endsWith('.cif')) score -= 5;
      // Prefer AF3's consolidated best model over per-seed samples.
      if (getBaseName(lower) === 'boltz_af3_model.cif') score -= 30;
      if (lower.includes('/model.cif') || lower.endsWith('model.cif')) score -= 8;
      if (lower.includes('seed-')) score += 8;
      else score -= 6;
      if (lower.includes('predicted')) score -= 1;
      if (lower.includes('model')) score -= 1;
      return { name, score };
    })
    .sort((a, b) => a.score - b.score || a.name.length - b.name.length);
  return candidates[0]?.name ?? null;
}

const PROTENIX_SUMMARY_SAMPLE_RE = /_summary_confidence_sample_(\d+)\.json$/i;
const ESMFOLD2_OUTPUT_ROOT = 'esmfold2/output/';
const PROTENIX_OUTPUT_ROOTS = ['protenix/output/', 'mol1/output/', ESMFOLD2_OUTPUT_ROOT];

function isUnderProtenixOutputRoot(name: string): boolean {
  const lower = name.toLowerCase();
  return PROTENIX_OUTPUT_ROOTS.some((root) => lower.startsWith(root));
}

async function chooseBestProtenixStructureAndConfidence(
  zip: JSZip,
  names: string[]
): Promise<{ structureFile: string | null; confidenceFile: string | null }> {
  const canonicalStructures = [
    'protenix/output/protenix_model_0.cif',
    'protenix/output/protenix_model_0.mmcif',
    'protenix/output/protenix_model_0.pdb'
  ];
  const canonicalConfidence = 'protenix/output/confidence_protenix_model_0.json';
  const canonicalStructure = canonicalStructures.find((candidate) => names.includes(candidate)) || null;
  if (canonicalStructure && names.includes(canonicalConfidence)) {
    return { structureFile: canonicalStructure, confidenceFile: canonicalConfidence };
  }

  const summaryCandidates = names.filter((name) => (
    isUnderProtenixOutputRoot(name)
    && name.toLowerCase().endsWith('.json')
    && PROTENIX_SUMMARY_SAMPLE_RE.test(getBaseName(name))
  ));
  if (summaryCandidates.length === 0) {
    return { structureFile: null, confidenceFile: null };
  }

  const scored: Array<{ file: string; score: number }> = [];
  for (const file of summaryCandidates) {
    const payload = await readZipJson(zip, file);
    if (!payload) continue;
    const score = toFiniteNumber(payload.ranking_score);
    if (score === null) continue;
    scored.push({ file, score });
  }
  if (scored.length === 0) {
    throw new Error('Protenix summary confidence exists but ranking_score is missing.');
  }
  scored.sort((a, b) => b.score - a.score || a.file.length - b.file.length);
  const selectedSummary = scored[0].file;
  const sampleMatch = PROTENIX_SUMMARY_SAMPLE_RE.exec(getBaseName(selectedSummary));
  if (!sampleMatch) {
    throw new Error(`Cannot parse sample index from Protenix summary: ${selectedSummary}`);
  }
  const sampleIndex = sampleMatch[1];
  const summaryDir = selectedSummary.includes('/') ? selectedSummary.slice(0, selectedSummary.lastIndexOf('/')) : '';
  const base = getBaseName(selectedSummary);
  const structureBase = base.replace(/_summary_confidence_sample_\d+\.json$/i, `_sample_${sampleIndex}`);
  const withSummaryDir = (file: string) => (summaryDir ? `${summaryDir}/${file}` : file);
  const structureCandidates = [
    withSummaryDir(`${structureBase}.cif`),
    withSummaryDir(`${structureBase}.mmcif`),
    withSummaryDir(`${structureBase}.pdb`)
  ];
  const structureFile = structureCandidates.find((candidate) => names.includes(candidate)) || null;
  if (!structureFile) {
    throw new Error(
      `Cannot locate Protenix structure for summary ${selectedSummary} (sample ${sampleIndex}).`
    );
  }
  return { structureFile, confidenceFile: selectedSummary };
}

function flattenNumberMatrix(values: unknown): number[] {
  if (!Array.isArray(values)) return [];
  const out: number[] = [];
  for (const row of values) {
    if (!Array.isArray(row)) continue;
    for (const value of row) {
      if (typeof value === 'number' && Number.isFinite(value)) {
        out.push(value);
      }
    }
  }
  return out;
}

function mean(values: number[]): number | null {
  if (!values.length) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

async function readZipJson(zip: JSZip, path: string | null): Promise<Record<string, unknown> | null> {
  if (!path) return null;
  const text = await zip.file(path)?.async('text');
  return parseJsonObject(text);
}

function normalizePlddt(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value >= 0 && value <= 1) return value * 100;
  return value;
}

function formatPlddtNumber(value: number): string {
  return normalizePlddt(value).toFixed(2);
}

function applyAtomPlddtToCifStructure(structureText: string, atomPlddts: number[]): string {
  if (!structureText || atomPlddts.length === 0) return structureText;
  const lines = structureText.split(/\r?\n/);
  let atomIndex = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (line !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const bFactorCol = headers.findIndex((header) => header.toLowerCase() === '_atom_site.b_iso_or_equiv');
    if (bFactorCol < 0) {
      i = headerIndex - 1;
      continue;
    }
    const elementCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const compCol = findHeaderIndex(headers, ['_atom_site.label_comp_id', '_atom_site.auth_comp_id']);
    const atomNameCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);

    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      // token 数与表头数必须严格相等：少列行（或异常引号切分）写入会错位
      // 后续所有原子的列，跳过且不消耗 atomIndex 会使对齐整体前移——两者都
      // 属数据异常，整行保原文并照常推进索引让末段 pLDDT 落空而非错位。
      if (tokens.length === headers.length) {
        // AF3 atom_plddts 不含水/氢，这些行不消耗数组
        const isWater = compCol >= 0 && WATER_COMP_IDS.has((tokens[compCol] || '').trim().toUpperCase());
        const element = elementCol >= 0 ? (tokens[elementCol] || '').trim() : '';
        const isHydrogen = isHydrogenLikeElement(element || (tokens[atomNameCol] || ''));
        if (!isWater && !isHydrogen && atomIndex < atomPlddts.length) {
          tokens[bFactorCol] = formatPlddtNumber(atomPlddts[atomIndex]);
          lines[rowIndex] = tokens.join(' ');
          atomIndex += 1;
        }
      }
      rowIndex += 1;
    }

    i = rowIndex - 1;
    if (atomIndex >= atomPlddts.length) break;
  }

  return lines.join('\n');
}

function applyAtomPlddtToPdbStructure(structureText: string, atomPlddts: number[]): string {
  if (!structureText || atomPlddts.length === 0) return structureText;
  const lines = structureText.split(/\r?\n/);
  let atomIndex = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!(line.startsWith('ATOM') || line.startsWith('HETATM'))) continue;
    // AF3 atom_plddts 不含水/氢，这些行不消耗数组
    const compId = line.slice(17, 20).trim().toUpperCase();
    const element = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const atomName = line.slice(12, 16).trim();
    if (WATER_COMP_IDS.has(compId) || isHydrogenLikeElement(element || atomName)) continue;
    if (atomIndex >= atomPlddts.length) break;

    const bFactor = normalizePlddt(atomPlddts[atomIndex]).toFixed(2).padStart(6);
    const padded = line.length >= 66 ? line : line.padEnd(66, ' ');
    lines[i] = `${padded.slice(0, 60)}${bFactor}${padded.slice(66)}`;
    atomIndex += 1;
  }

  return lines.join('\n');
}

function applyAtomPlddtToStructure(
  structureText: string,
  structureFormat: 'cif' | 'pdb',
  atomPlddts: number[]
): string {
  if (!atomPlddts.length) return structureText;
  if (structureFormat === 'pdb') return applyAtomPlddtToPdbStructure(structureText, atomPlddts);
  return applyAtomPlddtToCifStructure(structureText, atomPlddts);
}

function applyLigandAtomPlddtsByChainAndNameToCifStructure(
  structureText: string,
  atomPlddtsByChainAndName: Record<string, Record<string, number>>
): string {
  if (!structureText) return structureText;
  if (Object.keys(atomPlddtsByChainAndName).length === 0) return structureText;

  const lines = structureText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.toLowerCase().startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const groupCol = findHeaderIndex(headers, ['_atom_site.group_pdb']);
    const chainCol = findHeaderIndex(headers, ['_atom_site.label_asym_id', '_atom_site.auth_asym_id']);
    const seqCol = findHeaderIndex(headers, ['_atom_site.label_seq_id', '_atom_site.auth_seq_id']);
    const compCol = findHeaderIndex(headers, ['_atom_site.label_comp_id', '_atom_site.auth_comp_id']);
    const bFactorCol = findHeaderIndex(headers, ['_atom_site.b_iso_or_equiv']);
    const typeCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const atomIdCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);
    if (compCol < 0 || chainCol < 0 || bFactorCol < 0 || atomIdCol < 0) {
      i = headerIndex - 1;
      continue;
    }

    const firstResidueKeyByChain = new Map<string, string>();
    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      if (tokens.length >= headers.length) {
        const compId = stripCifTokenQuotes(tokens[compCol]).trim().toUpperCase();
        const groupPdb = groupCol >= 0 ? stripCifTokenQuotes(tokens[groupCol]).trim().toUpperCase() : '';
        const element = typeCol >= 0 ? stripCifTokenQuotes(tokens[typeCol]) : '';
        const atomName = stripCifTokenQuotes(tokens[atomIdCol]).trim();
        if (!compId || WATER_COMP_IDS.has(compId)) {
          rowIndex += 1;
          continue;
        }
        if (groupPdb) {
          if (groupPdb !== 'HETATM') {
            rowIndex += 1;
            continue;
          }
        } else if (POLYMER_COMP_IDS.has(compId)) {
          rowIndex += 1;
          continue;
        }
        if (isHydrogenLikeElement(element || atomName)) {
          rowIndex += 1;
          continue;
        }

        const chainIdRaw = stripCifTokenQuotes(tokens[chainCol]).trim();
        const chainId = chainIdRaw.toUpperCase();
        if (!chainId) {
          rowIndex += 1;
          continue;
        }
        const seqId = seqCol >= 0 ? stripCifTokenQuotes(tokens[seqCol]).trim() : '';
        const residueKey = `${chainId}|${seqId}|${compId}`;
        if (!firstResidueKeyByChain.has(chainId)) {
          firstResidueKeyByChain.set(chainId, residueKey);
        }
        if (firstResidueKeyByChain.get(chainId) !== residueKey) {
          rowIndex += 1;
          continue;
        }

        const byName = atomPlddtsByChainAndName[chainId];
        if (!byName || typeof byName !== 'object') {
          rowIndex += 1;
          continue;
        }
        const atomKey = normalizeAtomNameKey(atomName);
        if (!atomKey || !Object.prototype.hasOwnProperty.call(byName, atomKey)) {
          rowIndex += 1;
          continue;
        }
        tokens[bFactorCol] = formatPlddtNumber(byName[atomKey]);
        lines[rowIndex] = tokens.join(' ');
      }
      rowIndex += 1;
    }

    i = rowIndex - 1;
  }

  return lines.join('\n');
}

function applyLigandAtomPlddtsByChainAndNameToPdbStructure(
  structureText: string,
  atomPlddtsByChainAndName: Record<string, Record<string, number>>
): string {
  if (!structureText) return structureText;
  if (Object.keys(atomPlddtsByChainAndName).length === 0) return structureText;

  const lines = structureText.split(/\r?\n/);
  const firstResidueKeyByChain = new Map<string, string>();
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.startsWith('HETATM')) continue;

    const compId = line.slice(17, 20).trim().toUpperCase();
    if (!compId || WATER_COMP_IDS.has(compId)) continue;

    const atomName = line.slice(12, 16).trim();
    const rawElement = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const element = rawElement || atomName;
    if (isHydrogenLikeElement(element)) continue;

    const chainId = line.slice(21, 22).trim().toUpperCase();
    if (!chainId) continue;

    const seqId = `${line.slice(22, 26).trim()}${line.slice(26, 27).trim()}`;
    const residueKey = `${chainId}|${seqId}|${compId}`;
    if (!firstResidueKeyByChain.has(chainId)) {
      firstResidueKeyByChain.set(chainId, residueKey);
    }
    if (firstResidueKeyByChain.get(chainId) !== residueKey) continue;

    const byName = atomPlddtsByChainAndName[chainId];
    if (!byName || typeof byName !== 'object') continue;
    const atomKey = normalizeAtomNameKey(atomName);
    if (!atomKey || !Object.prototype.hasOwnProperty.call(byName, atomKey)) continue;

    const bFactor = normalizePlddt(byName[atomKey]).toFixed(2).padStart(6);
    const padded = line.length >= 66 ? line : line.padEnd(66, ' ');
    lines[i] = `${padded.slice(0, 60)}${bFactor}${padded.slice(66)}`;
  }

  return lines.join('\n');
}

function applyLigandAtomPlddtsByChainAndNameToStructure(
  structureText: string,
  structureFormat: 'cif' | 'pdb',
  atomPlddtsByChainAndName: Record<string, Record<string, number>>
): string {
  if (Object.keys(atomPlddtsByChainAndName).length === 0) return structureText;
  return structureFormat === 'pdb'
    ? applyLigandAtomPlddtsByChainAndNameToPdbStructure(structureText, atomPlddtsByChainAndName)
    : applyLigandAtomPlddtsByChainAndNameToCifStructure(structureText, atomPlddtsByChainAndName);
}

function normalizeAtomNameKey(raw: string): string {
  return String(raw || '').trim();
}

function toFiniteNumberArray(value: unknown): number[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item));
}

function normalizeLigandAtomPlddts(values: number[]): number[] {
  const normalized = values
    .filter((value) => Number.isFinite(value))
    .map((value) => normalizePlddt(value))
    .filter((value) => Number.isFinite(value));
  if (!normalized.length) return [];
  return normalized;
}

function normalizeLigandAtomPlddtsByChain(value: unknown): Record<string, number[]> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const byChain: Record<string, number[]> = {};
  for (const [rawChainId, rawValues] of Object.entries(value as Record<string, unknown>)) {
    const chainId = rawChainId.trim().toUpperCase();
    if (!chainId) continue;
    const parsed = normalizeLigandAtomPlddts(toFiniteNumberArray(rawValues));
    if (parsed.length === 0) continue;
    byChain[chainId] = parsed;
  }
  return byChain;
}

function normalizeLigandAtomPlddtsByChainAndName(value: unknown): Record<string, Record<string, number>> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const byChainAndName: Record<string, Record<string, number>> = {};
  for (const [rawChainId, rawNameMap] of Object.entries(value as Record<string, unknown>)) {
    const chainId = normalizeChainToken(rawChainId);
    if (!chainId || !rawNameMap || typeof rawNameMap !== 'object' || Array.isArray(rawNameMap)) continue;
    const nextMap: Record<string, number> = {};
    for (const [rawAtomName, rawPlddt] of Object.entries(rawNameMap as Record<string, unknown>)) {
      const atomKey = normalizeAtomNameKey(rawAtomName);
      if (!atomKey) continue;
      const value = Number(rawPlddt);
      if (!Number.isFinite(value)) continue;
      nextMap[atomKey] = normalizePlddt(value);
    }
    if (Object.keys(nextMap).length > 0) {
      byChainAndName[chainId] = nextMap;
    }
  }
  return byChainAndName;
}

function normalizeLigandAtomNameKeys(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const keys: string[] = [];
  const used = new Set<string>();
  for (const item of value) {
    const key = normalizeAtomNameKey(String(item || ''));
    if (!key || used.has(key)) continue;
    used.add(key);
    keys.push(key);
  }
  return keys;
}

function normalizeLigandAtomNameKeysByChain(value: unknown): Record<string, string[]> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const byChain: Record<string, string[]> = {};
  for (const [rawChainId, rawKeys] of Object.entries(value as Record<string, unknown>)) {
    const chainId = normalizeChainToken(rawChainId);
    if (!chainId) continue;
    const keys = normalizeLigandAtomNameKeys(rawKeys);
    if (keys.length === 0) continue;
    byChain[chainId] = keys;
  }
  return byChain;
}

function selectLigandAtomPlddtsByChain(
  confidence: Record<string, unknown>,
  byChain: Record<string, number[]>
): Record<string, number[]> {
  return selectByChainHints(confidence, byChain);
}

function selectLigandAtomPlddtsByChainAndName(
  confidence: Record<string, unknown>,
  byChainAndName: Record<string, Record<string, number>>
): Record<string, Record<string, number>> {
  return selectByChainHints(confidence, byChainAndName);
}

function selectLigandAtomNameKeysByChain(
  confidence: Record<string, unknown>,
  nameKeysByChain: Record<string, string[]>
): Record<string, string[]> {
  return selectByChainHints(confidence, nameKeysByChain);
}

function buildLigandAtomPlddtsFromNameMap(nameMap: Record<string, number>, orderedNameKeys: string[]): number[] {
  const values: number[] = [];
  const used = new Set<string>();

  for (const rawKey of orderedNameKeys) {
    const key = normalizeAtomNameKey(rawKey);
    if (!key || used.has(key) || !Object.prototype.hasOwnProperty.call(nameMap, key)) continue;
    const value = Number(nameMap[key]);
    if (!Number.isFinite(value)) continue;
    used.add(key);
    values.push(normalizePlddt(value));
  }

  for (const [rawKey, rawValue] of Object.entries(nameMap)) {
    const key = normalizeAtomNameKey(rawKey);
    if (!key || used.has(key)) continue;
    const value = Number(rawValue);
    if (!Number.isFinite(value)) continue;
    used.add(key);
    values.push(normalizePlddt(value));
  }

  return values;
}

function buildLigandAtomPlddtsByChainFromNameMaps(
  byChainAndName: Record<string, Record<string, number>>,
  nameKeysByChain: Record<string, string[]>,
  fallbackNameKeys: string[]
): Record<string, number[]> {
  const byChain: Record<string, number[]> = {};
  const chainIds = Object.keys(byChainAndName);
  const fallbackKeys = chainIds.length === 1 ? fallbackNameKeys : [];

  for (const [chainId, nameMap] of Object.entries(byChainAndName)) {
    const chainNameKeys = nameKeysByChain[chainId] || fallbackKeys;
    const values = buildLigandAtomPlddtsFromNameMap(nameMap, chainNameKeys);
    if (values.length === 0) continue;
    byChain[chainId] = values;
  }

  return byChain;
}

function inferSingleLigandChainIdFromCif(structureText: string): string | null {
  if (!structureText) return null;
  const polymerKeys = collectCifPolymerResidueKeys(structureText);
  const lines = structureText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.toLowerCase().startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const chainCol = findHeaderIndex(headers, ['_atom_site.label_asym_id', '_atom_site.auth_asym_id']);
    const seqCol = findHeaderIndex(headers, ['_atom_site.label_seq_id', '_atom_site.auth_seq_id']);
    const compCol = findHeaderIndex(headers, ['_atom_site.label_comp_id', '_atom_site.auth_comp_id']);
    const typeCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const atomIdCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);
    if (chainCol < 0 || compCol < 0) {
      i = headerIndex - 1;
      continue;
    }

    const chainSet = new Set<string>();
    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      if (tokens.length >= headers.length) {
        const compId = stripCifTokenQuotes(tokens[compCol]).trim().toUpperCase();
        const element = typeCol >= 0 ? stripCifTokenQuotes(tokens[typeCol]) : '';
        const atomName = atomIdCol >= 0 ? stripCifTokenQuotes(tokens[atomIdCol]) : '';
        if (!compId || WATER_COMP_IDS.has(compId)) {
          rowIndex += 1;
          continue;
        }
        if (isHydrogenLikeElement(element || atomName)) {
          rowIndex += 1;
          continue;
        }
        const chainIdRaw = stripCifTokenQuotes(tokens[chainCol]).trim();
        const chainId = chainIdRaw.toUpperCase();
        const seqId = seqCol >= 0 ? stripCifTokenQuotes(tokens[seqCol]).trim() : '';
        if (chainId && !polymerKeys.has(cifResidueKey(chainIdRaw, seqId, compId))) {
          chainSet.add(chainId);
        }
      }
      rowIndex += 1;
    }

    if (chainSet.size === 1) {
      return Array.from(chainSet)[0] || null;
    }

    i = rowIndex - 1;
  }

  return null;
}

function inferSingleLigandChainIdFromPdb(structureText: string): string | null {
  if (!structureText) return null;
  const lines = structureText.split(/\r?\n/);
  const chainSet = new Set<string>();
  for (const line of lines) {
    if (!line.startsWith('HETATM')) continue;
    const compId = line.slice(17, 20).trim().toUpperCase();
    if (!compId || WATER_COMP_IDS.has(compId)) continue;
    const atomName = line.slice(12, 16).trim();
    const rawElement = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const element = rawElement || atomName;
    if (isHydrogenLikeElement(element)) continue;
    const chainId = line.slice(21, 22).trim().toUpperCase();
    if (!chainId) continue;
    chainSet.add(chainId);
  }
  if (chainSet.size === 1) {
    return Array.from(chainSet)[0] || null;
  }
  return null;
}

function inferSingleLigandChainIdFromStructure(
  structureText: string,
  structureFormat: 'cif' | 'pdb'
): string | null {
  return structureFormat === 'pdb'
    ? inferSingleLigandChainIdFromPdb(structureText)
    : inferSingleLigandChainIdFromCif(structureText);
}

function readDeclaredLigandChainId(confidence: Record<string, unknown>): string | null {
  for (const key of ['requested_ligand_chain_id', 'ligand_chain_id', 'model_ligand_chain_id']) {
    const value = confidence[key];
    if (typeof value === 'string' && value.trim()) {
      return value.trim().toUpperCase();
    }
  }
  return null;
}

function normalizeResiduePlddtsByChain(value: unknown): Record<string, number[]> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const byChain: Record<string, number[]> = {};
  for (const [rawChainId, rawValues] of Object.entries(value as Record<string, unknown>)) {
    const chainId = rawChainId.trim().toUpperCase();
    if (!chainId) continue;
    const parsed = normalizeLigandAtomPlddts(toFiniteNumberArray(rawValues));
    if (parsed.length === 0) continue;
    byChain[chainId] = parsed;
  }
  return byChain;
}

function pickFirstLigandAtomPlddts(byChain: Record<string, number[]>): number[] {
  for (const values of Object.values(byChain)) {
    if (values.length > 0) return values;
  }
  return [];
}

function findHeaderIndex(headers: string[], names: string[]): number {
  const lowered = headers.map((header) => header.toLowerCase());
  for (const name of names) {
    const idx = lowered.indexOf(name.toLowerCase());
    if (idx >= 0) return idx;
  }
  return -1;
}

function extractLigandAtomPlddtsByChainFromCif(structureText: string): Record<string, number[]> {
  if (!structureText) return {};
  const polymerKeys = collectCifPolymerResidueKeys(structureText);
  const lines = structureText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.toLowerCase().startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const chainCol = findHeaderIndex(headers, ['_atom_site.label_asym_id', '_atom_site.auth_asym_id']);
    const seqCol = findHeaderIndex(headers, ['_atom_site.label_seq_id', '_atom_site.auth_seq_id']);
    const compCol = findHeaderIndex(headers, ['_atom_site.label_comp_id', '_atom_site.auth_comp_id']);
    const bFactorCol = findHeaderIndex(headers, ['_atom_site.b_iso_or_equiv']);
    const typeCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const atomIdCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);

    if (compCol < 0 || bFactorCol < 0) {
      i = headerIndex - 1;
      continue;
    }

    const residueChainByKey = new Map<string, string>();
    const ligandByResidue = new Map<string, number[]>();
    const firstResidueKeyByChain = new Map<string, string>();
    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      if (tokens.length >= headers.length) {
        const compId = stripCifTokenQuotes(tokens[compCol]).trim().toUpperCase();
        const bFactor = Number(stripCifTokenQuotes(tokens[bFactorCol]));
        const element = typeCol >= 0 ? stripCifTokenQuotes(tokens[typeCol]) : '';
        const atomName = atomIdCol >= 0 ? stripCifTokenQuotes(tokens[atomIdCol]) : '';
        if (!compId || !Number.isFinite(bFactor) || WATER_COMP_IDS.has(compId)) {
          rowIndex += 1;
          continue;
        }
        if (isHydrogenLikeElement(element || atomName)) {
          rowIndex += 1;
          continue;
        }
        const chainIdRaw = chainCol >= 0 ? stripCifTokenQuotes(tokens[chainCol]).trim() : '';
        const chainId = chainIdRaw.toUpperCase();
        if (!chainId) {
          rowIndex += 1;
          continue;
        }
        const seqId = seqCol >= 0 ? stripCifTokenQuotes(tokens[seqCol]).trim() : '';
        if (polymerKeys.has(cifResidueKey(chainIdRaw, seqId, compId))) {
          rowIndex += 1;
          continue;
        }
        const residueKey = `${chainId}|${seqId}|${compId}`;
        if (!firstResidueKeyByChain.has(chainId)) {
          firstResidueKeyByChain.set(chainId, residueKey);
          residueChainByKey.set(residueKey, chainId);
          ligandByResidue.set(residueKey, []);
        }
        if (firstResidueKeyByChain.get(chainId) === residueKey) {
          const rowValues = ligandByResidue.get(residueKey);
          if (rowValues) {
            rowValues.push(bFactor);
          }
        }
      }
      rowIndex += 1;
    }

    const byChain: Record<string, number[]> = {};
    for (const [residueKey, values] of ligandByResidue.entries()) {
      const chainId = residueChainByKey.get(residueKey);
      if (!chainId) continue;
      const normalized = normalizeLigandAtomPlddts(values);
      if (normalized.length === 0) continue;
      byChain[chainId] = normalized;
    }
    if (Object.keys(byChain).length > 0) {
      return byChain;
    }
    i = rowIndex - 1;
  }
  return {};
}

function extractLigandAtomPlddtsByChainFromPdb(structureText: string): Record<string, number[]> {
  if (!structureText) return {};
  const lines = structureText.split(/\r?\n/);
  const firstResidueKeyByChain = new Map<string, string>();
  const ligandByResidue = new Map<string, number[]>();

  for (const line of lines) {
    if (!line.startsWith('HETATM')) continue;
    const compId = line.slice(17, 20).trim().toUpperCase();
    if (!compId || WATER_COMP_IDS.has(compId)) continue;

    const atomName = line.slice(12, 16).trim();
    const rawElement = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const element = rawElement || atomName;
    if (isHydrogenLikeElement(element)) continue;

    const bFactorToken = line.slice(60, 66).trim();
    const bFactor = Number.parseFloat(bFactorToken);
    if (!Number.isFinite(bFactor)) continue;

    const chainId = line.slice(21, 22).trim().toUpperCase();
    if (!chainId) continue;
    const seqId = `${line.slice(22, 26).trim()}${line.slice(26, 27).trim()}`;
    const residueKey = `${chainId}|${seqId}|${compId}`;
    if (!firstResidueKeyByChain.has(chainId)) {
      firstResidueKeyByChain.set(chainId, residueKey);
      ligandByResidue.set(residueKey, []);
    }
    if (firstResidueKeyByChain.get(chainId) === residueKey) {
      const rowValues = ligandByResidue.get(residueKey);
      if (rowValues) {
        rowValues.push(bFactor);
      }
    }
  }

  const byChain: Record<string, number[]> = {};
  for (const [chainId, residueKey] of firstResidueKeyByChain.entries()) {
    const values = ligandByResidue.get(residueKey) || [];
    const normalized = normalizeLigandAtomPlddts(values);
    if (normalized.length === 0) continue;
    byChain[chainId] = normalized;
  }
  return byChain;
}

function extractLigandAtomPlddtsByChainFromStructure(
  structureText: string,
  structureFormat: 'cif' | 'pdb'
): Record<string, number[]> {
  if (!structureText) return {};
  return structureFormat === 'pdb'
    ? extractLigandAtomPlddtsByChainFromPdb(structureText)
    : extractLigandAtomPlddtsByChainFromCif(structureText);
}

function extractChainMeanPlddtFromCif(structureText: string): Record<string, number> {
  if (!structureText) return {};
  const lines = structureText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.toLowerCase().startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const chainCol = findHeaderIndex(headers, ['_atom_site.label_asym_id', '_atom_site.auth_asym_id']);
    const bFactorCol = findHeaderIndex(headers, ['_atom_site.b_iso_or_equiv']);
    const typeCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const atomIdCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);
    if (chainCol < 0 || bFactorCol < 0) {
      i = headerIndex - 1;
      continue;
    }

    const sums = new Map<string, { sum: number; count: number }>();
    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      if (tokens.length >= headers.length) {
        const chainId = stripCifTokenQuotes(tokens[chainCol]).trim();
        const bFactor = Number(stripCifTokenQuotes(tokens[bFactorCol]));
        const element = typeCol >= 0 ? stripCifTokenQuotes(tokens[typeCol]) : '';
        const atomName = atomIdCol >= 0 ? stripCifTokenQuotes(tokens[atomIdCol]) : '';
        if (!chainId || !Number.isFinite(bFactor) || isHydrogenLikeElement(element || atomName)) {
          rowIndex += 1;
          continue;
        }
        const current = sums.get(chainId);
        if (current) {
          current.sum += bFactor;
          current.count += 1;
        } else {
          sums.set(chainId, { sum: bFactor, count: 1 });
        }
      }
      rowIndex += 1;
    }

    const output: Record<string, number> = {};
    for (const [chainId, item] of sums.entries()) {
      if (item.count > 0) {
        output[chainId] = normalizePlddt(item.sum / item.count);
      }
    }
    return output;
  }
  return {};
}

function extractChainMeanPlddtFromPdb(structureText: string): Record<string, number> {
  if (!structureText) return {};
  const lines = structureText.split(/\r?\n/);
  const sums = new Map<string, { sum: number; count: number }>();

  for (const line of lines) {
    if (!(line.startsWith('ATOM') || line.startsWith('HETATM'))) continue;
    const chainId = line.slice(21, 22).trim();
    if (!chainId) continue;
    const atomName = line.slice(12, 16).trim();
    const rawElement = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const element = rawElement || atomName;
    if (isHydrogenLikeElement(element)) continue;

    const bFactor = Number.parseFloat(line.slice(60, 66).trim());
    if (!Number.isFinite(bFactor)) continue;

    const current = sums.get(chainId);
    if (current) {
      current.sum += bFactor;
      current.count += 1;
    } else {
      sums.set(chainId, { sum: bFactor, count: 1 });
    }
  }

  const output: Record<string, number> = {};
  for (const [chainId, item] of sums.entries()) {
    if (item.count > 0) {
      output[chainId] = normalizePlddt(item.sum / item.count);
    }
  }
  return output;
}

function extractChainMeanPlddtFromStructure(structureText: string, structureFormat: 'cif' | 'pdb'): Record<string, number> {
  return structureFormat === 'pdb'
    ? extractChainMeanPlddtFromPdb(structureText)
    : extractChainMeanPlddtFromCif(structureText);
}

function extractResiduePlddtsByChainFromCif(structureText: string): Record<string, number[]> {
  if (!structureText) return {};
  const lines = structureText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== 'loop_') continue;

    let headerIndex = i + 1;
    const headers: string[] = [];
    while (headerIndex < lines.length) {
      const rawHeader = lines[headerIndex].trim();
      if (!rawHeader.startsWith('_')) break;
      headers.push(rawHeader);
      headerIndex += 1;
    }

    if (!headers.some((header) => header.toLowerCase().startsWith('_atom_site.'))) {
      i = headerIndex - 1;
      continue;
    }

    const groupCol = findHeaderIndex(headers, ['_atom_site.group_pdb']);
    const chainCol = findHeaderIndex(headers, ['_atom_site.label_asym_id', '_atom_site.auth_asym_id']);
    const seqCol = findHeaderIndex(headers, ['_atom_site.label_seq_id', '_atom_site.auth_seq_id']);
    const compCol = findHeaderIndex(headers, ['_atom_site.label_comp_id', '_atom_site.auth_comp_id']);
    const bFactorCol = findHeaderIndex(headers, ['_atom_site.b_iso_or_equiv']);
    const typeCol = findHeaderIndex(headers, ['_atom_site.type_symbol']);
    const atomIdCol = findHeaderIndex(headers, ['_atom_site.label_atom_id', '_atom_site.auth_atom_id']);

    if (chainCol < 0 || seqCol < 0 || compCol < 0 || bFactorCol < 0) {
      i = headerIndex - 1;
      continue;
    }

    const polymerKeys = collectCifPolymerResidueKeys(structureText);
    const residueStats = new Map<string, { chainId: string; sum: number; count: number }>();
    const residueOrderByChain = new Map<string, string[]>();
    let rowIndex = headerIndex;
    while (rowIndex < lines.length) {
      const rawRow = lines[rowIndex];
      const row = rawRow.trim();
      if (!row || row === '#') {
        rowIndex += 1;
        continue;
      }
      if (row === 'loop_' || row.startsWith('_')) break;

      const tokens = tokenizeCifRow(rawRow);
      if (tokens.length >= headers.length) {
        const compId = stripCifTokenQuotes(tokens[compCol]).trim().toUpperCase();
        const groupPdb = groupCol >= 0 ? stripCifTokenQuotes(tokens[groupCol]).trim().toUpperCase() : '';
        const chainToken = stripCifTokenQuotes(tokens[chainCol]).trim();
        const chainId = chainToken.toUpperCase();
        const seqId = stripCifTokenQuotes(tokens[seqCol]).trim();
        const bFactor = Number(stripCifTokenQuotes(tokens[bFactorCol]));
        const element = typeCol >= 0 ? stripCifTokenQuotes(tokens[typeCol]) : '';
        const atomName = atomIdCol >= 0 ? stripCifTokenQuotes(tokens[atomIdCol]) : '';
        if (!chainId || !seqId || !compId || !Number.isFinite(bFactor)) {
          rowIndex += 1;
          continue;
        }
        if (seqId === '.' || seqId === '?') {
          rowIndex += 1;
          continue;
        }
        if (isHydrogenLikeElement(element || atomName)) {
          rowIndex += 1;
          continue;
        }
        if (!polymerKeys.has(cifResidueKey(chainToken, seqId, compId)) && groupPdb !== 'ATOM') {
          rowIndex += 1;
          continue;
        }

        const residueKey = `${chainId}|${seqId}|${compId}`;
        const current = residueStats.get(residueKey);
        if (current) {
          current.sum += bFactor;
          current.count += 1;
        } else {
          residueStats.set(residueKey, { chainId, sum: bFactor, count: 1 });
          const chainOrder = residueOrderByChain.get(chainId) || [];
          chainOrder.push(residueKey);
          residueOrderByChain.set(chainId, chainOrder);
        }
      }
      rowIndex += 1;
    }

    const byChain: Record<string, number[]> = {};
    for (const [chainId, residueOrder] of residueOrderByChain.entries()) {
      const values: number[] = [];
      for (const key of residueOrder) {
        const stat = residueStats.get(key);
        if (!stat || stat.count <= 0) continue;
        values.push(normalizePlddt(stat.sum / stat.count));
      }
      const normalized = normalizeLigandAtomPlddts(values);
      if (normalized.length > 0) {
        byChain[chainId] = normalized;
      }
    }
    if (Object.keys(byChain).length > 0) {
      return byChain;
    }
    i = rowIndex - 1;
  }
  return {};
}

function extractResiduePlddtsByChainFromPdb(structureText: string): Record<string, number[]> {
  if (!structureText) return {};
  const lines = structureText.split(/\r?\n/);
  const residueStats = new Map<string, { chainId: string; sum: number; count: number }>();
  const residueOrderByChain = new Map<string, string[]>();

  for (const line of lines) {
    if (!line.startsWith('ATOM')) continue;
    const chainId = line.slice(21, 22).trim().toUpperCase();
    const seqId = `${line.slice(22, 26).trim()}${line.slice(26, 27).trim()}`;
    const compId = line.slice(17, 20).trim().toUpperCase();
    const atomName = line.slice(12, 16).trim();
    const rawElement = line.length >= 78 ? line.slice(76, 78).trim() : '';
    const element = rawElement || atomName;
    const bFactor = Number.parseFloat(line.slice(60, 66).trim());
    if (!chainId || !seqId || !compId || !Number.isFinite(bFactor) || isHydrogenLikeElement(element)) continue;

    const residueKey = `${chainId}|${seqId}|${compId}`;
    const current = residueStats.get(residueKey);
    if (current) {
      current.sum += bFactor;
      current.count += 1;
    } else {
      residueStats.set(residueKey, { chainId, sum: bFactor, count: 1 });
      const chainOrder = residueOrderByChain.get(chainId) || [];
      chainOrder.push(residueKey);
      residueOrderByChain.set(chainId, chainOrder);
    }
  }

  const byChain: Record<string, number[]> = {};
  for (const [chainId, residueOrder] of residueOrderByChain.entries()) {
    const values: number[] = [];
    for (const key of residueOrder) {
      const stat = residueStats.get(key);
      if (!stat || stat.count <= 0) continue;
      values.push(normalizePlddt(stat.sum / stat.count));
    }
    const normalized = normalizeLigandAtomPlddts(values);
    if (normalized.length > 0) {
      byChain[chainId] = normalized;
    }
  }
  return byChain;
}

function extractResiduePlddtsByChainFromStructure(
  structureText: string,
  structureFormat: 'cif' | 'pdb'
): Record<string, number[]> {
  if (!structureText) return {};
  return structureFormat === 'pdb'
    ? extractResiduePlddtsByChainFromPdb(structureText)
    : extractResiduePlddtsByChainFromCif(structureText);
}

const DESIGN_RANK_RE = /(?:^|\/)rank_(\d+)(?:_|\.|$)/i;

const PEPTIDE_CANDIDATE_RESIDUE_KEYS = [
  'residue_plddt',
  'residue_plddts',
  'plddts',
  'residue_confidence',
  'residue_confidences',
  'residue_scores',
  'per_residue_plddt',
  'per_residue_confidence',
  'binder_residue_plddt',
  'binder_residue_plddts',
  'binder_plddt_per_residue',
  'plddt_per_residue',
  'plddt_by_residue',
  'aa_plddt',
  'aa_plddts',
  'token_plddt',
  'token_plddts',
  'ligand_residue_plddt',
  'ligand_residue_plddts',
  'residue_plddt_by_chain',
  'residuePlddtByChain',
  'residue_plddts_by_chain',
  'chain_residue_plddt',
  'chain_plddt',
  'chain_plddts'
];


function extractPeptideCandidateModificationPayload(row: Record<string, unknown>): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  for (const key of PEPTIDE_CANDIDATE_MODIFICATION_KEYS) {
    const value = row[key];
    if (Array.isArray(value) && value.length > 0) {
      payload.modifications = value;
      return payload;
    }
  }
  for (const path of ['result.modifications', 'prediction.modifications', 'metadata.modifications', 'structure_payload.modifications']) {
    const value = readObjectPathLoose(row, path);
    if (Array.isArray(value) && value.length > 0) {
      payload.modifications = value;
      return payload;
    }
  }
  return payload;
}

function extractPeptideCandidateResiduePayload(row: Record<string, unknown>): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  for (const key of PEPTIDE_CANDIDATE_RESIDUE_KEYS) {
    if (Object.prototype.hasOwnProperty.call(row, key)) {
      payload[key] = row[key];
    }
  }
  for (const alias of PEPTIDE_CANDIDATE_RESIDUE_PATH_ALIASES) {
    if (Object.prototype.hasOwnProperty.call(payload, alias.asKey)) continue;
    const value = readObjectPathLoose(row, alias.path);
    if (value !== undefined) {
      payload[alias.asKey] = value;
    }
  }
  return payload;
}

function countLooseFiniteNumbers(value: unknown): number {
  if (Array.isArray(value)) {
    return value.reduce<number>((sum, item) => sum + countLooseFiniteNumbers(item), 0);
  }
  if (value && typeof value === 'object') {
    return Object.values(value as Record<string, unknown>).reduce<number>(
      (sum, item) => sum + countLooseFiniteNumbers(item),
      0
    );
  }
  return readFiniteNumberLoose(value) !== null ? 1 : 0;
}

function peptideResiduePayloadHasUsableSeries(payload: Record<string, unknown>, sequenceLength: number): boolean {
  const minUsableLength = Math.max(1, Math.min(sequenceLength > 0 ? sequenceLength : 4, 4));
  return Object.values(payload).some((value) => countLooseFiniteNumbers(value) >= minUsableLength);
}

function resolveDesignStructurePathFromRow(
  row: Record<string, unknown>,
  structureByName: Set<string>,
  structurePathByBaseName: Map<string, string>
): string {
  const directCandidates = [
    'structure_path',
    'structure_file',
    'structurePath',
    'structureFile',
    'structure_name',
    'structureName',
    'path',
    'file',
    'model_path',
    'model_file'
  ];
  for (const key of directCandidates) {
    const raw = asString(row[key]).trim();
    if (!raw) continue;
    if (structureByName.has(raw)) return raw;
    const byBaseName = structurePathByBaseName.get(getBaseName(raw).toLowerCase());
    if (byBaseName) return byBaseName;
  }
  return '';
}

export interface PeptideCandidateSummarySource {
  path: string;
  payload: Record<string, unknown>;
}

/** Downsampled PAE matrix + chain bounds from a full_data sample json. */
async function attachPaeMatrixFromFullData(
  zip: JSZip,
  names: string[],
  confidence: Record<string, unknown>
): Promise<void> {
  const fullName = names.find(
    (n) => n.includes('full_data') && n.toLowerCase().endsWith('.json')
  );
  if (!fullName) return;
  try {
    const fdRaw = (await readZipJson(zip, fullName)) as {
      token_pair_pae?: unknown;
      token_asym_id?: unknown;
    } | null;
    if (!fdRaw) return;
    const pae = flattenNumberMatrix(fdRaw.token_pair_pae);
    const asym = Array.isArray(fdRaw.token_asym_id)
      ? (fdRaw.token_asym_id as number[])
      : null;
    if (pae.length === 0 || !asym || asym.length !== pae.length) return;
    // flattenNumberMatrix returns a row-major flat array; re-rasterize at the
    // downsample stride into a square matrix.
    const n0 = Math.round(Math.sqrt(pae.length));
    const down = Math.max(1, Math.ceil(n0 / 256));
    const n = Math.floor(n0 / down) * down;
    const matrix: number[][] = [];
    for (let i = 0; i < n; i += down) {
      const row: number[] = [];
      for (let j = 0; j < n; j += down) {
        row.push(pae[i * n0 + j]);
      }
      matrix.push(row);
    }
    const bounds: Array<{ chain: number; start: number; end: number }> = [];
    asym.forEach((a, idx) => {
      const last = bounds[bounds.length - 1];
      if (last && last.chain === a) last.end = idx;
      else bounds.push({ chain: a, start: idx, end: idx });
    });
    confidence.pae_matrix = matrix;
    confidence.pae_chain_bounds = bounds;
  } catch {
    // Missing or malformed full_data: the heatmap simply stays hidden.
  }
}

/**
 * Pick the candidate rows a peptide-design archive should display.
 *
 * `top_results` is the run's CURATED deliverable: rank-sorted, one row per
 * shipped structure. `design_results.json` instead serializes every evaluated
 * candidate in COMPLETION order (early-generation junk first, no rank on
 * non-elite rows). Comparing arrays by length alone preferred the raw dump, so
 * the candidate list opened on generation-1 rows with fabricated ranks and the
 * promoted task-level iptm/plddt described the first-evaluated candidate
 * instead of the best one. A canonical top_results array therefore wins
 * outright; the length/priority comparison only orders the legacy fallbacks.
 */
export function selectPeptideCandidateRowsFromSummaries(
  sources: PeptideCandidateSummarySource[]
): Array<Record<string, unknown>> {
  const summarySourcePriority = (path: string): number => {
    const base = getBaseName(path).toLowerCase();
    if (base.includes('design_results')) return 0;
    if (base.includes('best_sequences')) return 1;
    if (base === 'results_summary.json') return 2;
    return 3;
  };
  const candidatePathsForSummary = (path: string): string[] => {
    const base = getBaseName(path).toLowerCase();
    if (base.includes('design_results')) {
      return [
        'design_results',
        'results.design_results',
        'peptide_design.design_results',
        'candidates',
        'results.candidates',
        'peptide_design.candidates',
        'top_results',
        'best_sequences',
        'results.best_sequences',
        'peptide_design.best_sequences',
        'peptide_results'
      ];
    }
    return [
      'top_results',
      'best_sequences',
      'peptide_design.best_sequences',
      'peptide_design.candidates',
      'results.best_sequences',
      'results.candidates',
      'peptide_results',
      'candidates',
      'design_results',
      'results.design_results',
      'peptide_design.design_results'
    ];
  };

  let rows: Array<Record<string, unknown>> = [];
  let rowsSourcePriority = Number.POSITIVE_INFINITY;
  let rowsFromCanonicalTopResults = false;
  for (const source of sources) {
    const canonicalRows = readFirstObjectArrayPath(source.payload, ['top_results']);
    const nextRows = canonicalRows.length > 0
      ? canonicalRows
      : readFirstObjectArrayPath(source.payload, candidatePathsForSummary(source.path));
    if (nextRows.length === 0) continue;
    const nextFromCanonicalTopResults = canonicalRows.length > 0;
    const sourcePriority = summarySourcePriority(source.path);
    const beatsCurrent = nextFromCanonicalTopResults !== rowsFromCanonicalTopResults
      ? nextFromCanonicalTopResults
      : nextRows.length > rows.length ||
        (nextRows.length === rows.length && sourcePriority < rowsSourcePriority);
    if (beatsCurrent) {
      rows = nextRows;
      rowsSourcePriority = sourcePriority;
      rowsFromCanonicalTopResults = nextFromCanonicalTopResults;
    }
  }
  return rows;
}

async function parsePeptideDesignCandidatesFromBundle(
  zip: JSZip,
  names: string[],
  options?: { preservePeptideCandidateStructureText?: boolean }
): Promise<Array<Record<string, unknown>>> {
  const preservePeptideCandidateStructureText = Boolean(options?.preservePeptideCandidateStructureText);
  const summarySourcePriority = (path: string): number => {
    const base = getBaseName(path).toLowerCase();
    if (base.includes('design_results')) return 0;
    if (base.includes('best_sequences')) return 1;
    if (base === 'results_summary.json') return 2;
    return 3;
  };
  const summaryCandidates = names
    .filter((name) => {
      const base = getBaseName(name).toLowerCase();
      if (!base.endsWith('.json')) return false;
      if (base === 'results_summary.json') return true;
      return base.includes('design_results') || base.includes('best_sequences');
    })
    .sort((a, b) => {
      const priorityDelta = summarySourcePriority(a) - summarySourcePriority(b);
      if (priorityDelta !== 0) return priorityDelta;
      return a.length - b.length;
    });
  if (summaryCandidates.length === 0) return [];

  const sources: PeptideCandidateSummarySource[] = [];
  for (const summaryPath of summaryCandidates) {
    const payload = await readZipJson(zip, summaryPath);
    if (payload && typeof payload === 'object' && !Array.isArray(payload)) {
      sources.push({ path: summaryPath, payload: payload as Record<string, unknown> });
    }
  }
  let rows = selectPeptideCandidateRowsFromSummaries(sources);

  // RFD4 strategy archives carry no design_results summaries; the
  // verification manifest is the candidate list (one row per dispatched
  // verification, linked to its mol1 task and generated structure).
  if (rows.length === 0) {
    const manifestPath = names.find((name) => getBaseName(name).toLowerCase() === 'verification_manifest.json');
    if (!manifestPath) return [];
    const manifest = await readZipJson(zip, manifestPath);
    const verifications = manifest && typeof manifest === 'object' && !Array.isArray(manifest)
      ? (manifest as Record<string, unknown>).verifications
      : null;
    if (!Array.isArray(verifications) || verifications.length === 0) return [];
    const manifestRows: Array<Record<string, unknown>> = [];
    for (const raw of verifications) {
      if (!raw || typeof raw !== 'object') continue;
      const v = raw as Record<string, unknown>;
      const label = String(v.design ?? '').trim();
      const sequence = String(v.sequence ?? '').trim();
      if (!label || !sequence) continue;
      manifestRows.push({
        id: label,
        label,
        name: label,
        sequence,
        peptide_sequence: sequence,
        backend: String(v.backend ?? ''),
        task_id: String(v.task_id ?? ''),
        modifications: Array.isArray(v.modifications) ? v.modifications : [],
        structure_name: `gen/${label}/${label}_generated.cif`,
        source: 'rfd4_verification'
      });
    }
    rows = manifestRows;
  }

  const structureFiles = names
    .filter((name) => {
      const lower = name.toLowerCase();
      if (!/\.(cif|mmcif|pdb)$/i.test(lower)) return false;
      if (lower.includes('af3/output/')) return false;
      if (lower.includes('confidence_') || lower.includes('summary_confidence')) return false;
      // Prefer design structure folders, but still allow rank_* files elsewhere.
      return (
        lower.startsWith('structures/') ||
        lower.includes('/structures/') ||
        lower.includes('/designs/') ||
        lower.includes('/results/') ||
        DESIGN_RANK_RE.test(lower)
      );
    })
    .map((name) => {
      const match = DESIGN_RANK_RE.exec(name);
      const rank = match ? Number(match[1]) : Number.NaN;
      return {
        name,
        rank: Number.isFinite(rank) ? rank : Number.MAX_SAFE_INTEGER,
        hasRank: Number.isFinite(rank)
      };
    })
    .sort((a, b) => {
      if (a.hasRank !== b.hasRank) return a.hasRank ? -1 : 1;
      return a.rank - b.rank || a.name.localeCompare(b.name);
    });

  const byRank = new Map<number, string>();
  structureFiles.forEach((item, index) => {
    const resolvedRank = Number.isFinite(item.rank) && item.rank > 0 ? item.rank : index + 1;
    if (!byRank.has(resolvedRank)) byRank.set(resolvedRank, item.name);
  });
  const structureByName = new Set(structureFiles.map((item) => item.name));
  const structurePathByBaseName = new Map<string, string>();
  structureFiles.forEach((item) => {
    const base = getBaseName(item.name).toLowerCase();
    if (!structurePathByBaseName.has(base)) {
      structurePathByBaseName.set(base, item.name);
    }
  });

  const candidates: Array<Record<string, unknown>> = [];
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    const rankRaw =
      readFiniteNumberLoose(row.rank) ??
      readFiniteNumberLoose(row.ranking) ??
      readFiniteNumberLoose(row.order) ??
      index + 1;
    const rank = Math.max(1, Math.floor(rankRaw));
    // Preferred-structure archives contain only ONE candidate structure while
    // design_results still lists every row. A positional fallback would then
    // stamp that single file's name onto unrelated rows ("rank_01 candidate →
    // rank_02.pdb"), so it is only safe when rows and files are 1:1 aligned.
    const positionalStructureFile =
      structureFiles.length === rows.length ? structureFiles[index]?.name || '' : '';
    // Manifest rows name their own gen/<label> structure; a rank or positional
    // guess would stamp unrelated files onto them.
    const isManifestRow = asString(row.source) === 'rfd4_verification';
    const structurePath =
      resolveDesignStructurePathFromRow(row, structureByName, structurePathByBaseName) ||
      (!isManifestRow ? byRank.get(rank) || positionalStructureFile || '' : '');
    const structureFormat: 'cif' | 'pdb' = getBaseName(structurePath).toLowerCase().endsWith('.pdb') ? 'pdb' : 'cif';
    const residuePayload = extractPeptideCandidateResiduePayload(row);
    const modificationPayload = extractPeptideCandidateModificationPayload(row);
    const sequence = firstNonEmptyTextByKeys(row, [
      'peptide_sequence',
      'binder_sequence',
      'candidate_sequence',
      'designed_sequence',
      'sequence'
    ]);
    const shouldExtractResiduePlddtFromStructure =
      Boolean(structurePath) && !peptideResiduePayloadHasUsableSeries(residuePayload, sequence.replace(/\s+/g, '').length);
    const structureText =
      (preservePeptideCandidateStructureText || shouldExtractResiduePlddtFromStructure) && structurePath
        ? (await zip.file(structurePath)?.async('text')) || ''
        : '';
    const structureResiduePlddtByChain = shouldExtractResiduePlddtFromStructure
      ? extractResiduePlddtsByChainFromStructure(structureText, structureFormat)
      : {};
    if (hasNonEmptyResiduePlddtByChain(structureResiduePlddtByChain)) {
      residuePayload.residue_plddt_by_chain = structureResiduePlddtByChain;
    }
    const candidate: Record<string, unknown> = {
      rank,
      generation: readFiniteNumberLoose(row.generation) ?? readFiniteNumberLoose(row.iteration),
      sequence,
      score:
        readFiniteNumberLoose(row.composite_score) ??
        readFiniteNumberLoose(row.score) ??
        readFiniteNumberLoose(row.fitness) ??
        readFiniteNumberLoose(row.objective),
      interface_metric:
        readFiniteNumberLoose(row.ligand_ipsae_max) ??
        readFiniteNumberLoose(row.ipsae_dom) ??
        readFiniteNumberLoose(row.pair_iptm_target_binder) ??
        readFiniteNumberLoose(row.pair_iptm) ??
        readFiniteNumberLoose(row.iptm),
      interface_metric_label:
        readFiniteNumberLoose(row.ligand_ipsae_max) !== null || readFiniteNumberLoose(row.ipsae_dom) !== null ? 'ipSAE' : 'ipTM',
      iptm: readFiniteNumberLoose(row.pair_iptm_target_binder) ?? readFiniteNumberLoose(row.pair_iptm) ?? readFiniteNumberLoose(row.iptm),
      pair_iptm: readFiniteNumberLoose(row.pair_iptm),
      pair_iptm_target_binder: readFiniteNumberLoose(row.pair_iptm_target_binder),
      pair_iptm_target_linker: readFiniteNumberLoose(row.pair_iptm_target_linker),
      pair_iptm_formula: asString(row.pair_iptm_formula),
      plddt:
        readFiniteNumberLoose(row.binder_avg_plddt) ??
        readFiniteNumberLoose(row.plddt) ??
        readFiniteNumberLoose(row.ligand_mean_plddt) ??
        readFiniteNumberLoose(row.mean_plddt),
      target_chain_id: asString(row.target_chain_id),
      binder_chain_id: asString(row.binder_chain_id),
      linker_chain_id: asString(row.linker_chain_id),
      ...modificationPayload,
      ...residuePayload,
      structure_name: getBaseName(structurePath) || asString(row.structure_name).trim(),
      structure_format: structureFormat
    };
    if (preservePeptideCandidateStructureText && structureText.trim()) {
      candidate.structure_text = structureText;
    }
    candidates.push(candidate);
  }

  return candidates.filter((item) => {
    const sequence = asString(item.sequence).trim();
    const structureName = asString(item.structure_name).trim();
    return Boolean(sequence || structureName);
  });
}

interface ParseResultBundleOptions {
  preservePeptideCandidateStructureText?: boolean;
  preferredStructureName?: string;
}

export function residueMeansFromAtomPlddts(atomPlddts: number[], sizes: number[]): number[] {
  const means: number[] = [];
  let offset = 0;
  for (const size of sizes) {
    const atoms = atomPlddts.slice(offset, offset + size);
    if (atoms.length !== size) return [];
    means.push(normalizePlddt(atoms.reduce((sum, value) => sum + value, 0) / size));
    offset += size;
  }
  return offset === atomPlddts.length ? means : [];
}

async function readMoleculeResidues(zip: JSZip): Promise<Record<string, number[]>> {
  const member = zip.file('af3/cyclic_residues.json');
  if (!member) return {};
  return normalizeLigandAtomPlddtsByChain(JSON.parse(await member.async('text')));
}

export async function parseResultBundle(blob: Blob, options?: ParseResultBundleOptions): Promise<ParsedResultBundle | null> {
  const preservePeptideCandidateStructureText = Boolean(options?.preservePeptideCandidateStructureText);
  const preferredStructureName = asString(options?.preferredStructureName).trim();
  const { default: JSZipLib } = await import('jszip');
  const zip = await JSZipLib.loadAsync(blob);
  const names = Object.keys(zip.files).filter((name) => !zip.files[name]?.dir);
  const isAf3 = names.some((name) => name.toLowerCase().includes('af3/output/'));
  // mol1/esmfold2 与 protenix2dock 的置信度载荷同形，按 protenix 契约解析
  const isEsMfold2 = names.some((name) => name.toLowerCase().includes(ESMFOLD2_OUTPUT_ROOT));
  const isProtenix = names.some((name) => (
    PROTENIX_OUTPUT_ROOTS.some((root) => name.toLowerCase().includes(root))
  ));
  const isNesso = names.some((name) => name.toLowerCase() === 'nesso/manifest.json');
  // HALO lead-optimization bundles are structureless run artifacts keyed on a
  // top-level halo_results.json (engine marker inside). The name deliberately
  // avoids the peptide design_results scanner, and the early return keeps the
  // peptide/af3/protenix branches from touching it.
  const haloResultsFile = names.find((name) => getBaseName(name).toLowerCase() === 'halo_results.json');
  if (haloResultsFile) {
    const halo = await readZipJson(zip, haloResultsFile);
    if (halo && typeof halo === 'object' && !Array.isArray(halo) && halo.engine === 'halo') {
      const candidates = Array.isArray(halo.candidates)
        ? (halo.candidates as unknown[]).filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === 'object')
        : [];
      const roundsLog = Array.isArray(halo.rounds_log)
        ? (halo.rounds_log as unknown[]).filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === 'object')
        : [];
      const confidence: Record<string, unknown> = {
        backend: 'halo',
        engine: 'halo',
        lead_opt_halo: {
          mode: halo.mode,
          backend: halo.backend,
          rounds_completed: halo.rounds_completed,
          total_rounds: halo.total_rounds,
          rounds_log: roundsLog,
          candidates,
          candidate_count: candidates.length,
        },
      };
      return {
        structureText: '',
        structureFormat: 'cif',
        structureName: 'halo_results.json',
        confidence,
        affinity: {}
      };
    }
  }
  if (isNesso) {
    if (preferredStructureName) {
      throw new Error('Nesso results do not contain a structure file.');
    }
    const affinityCandidates = names
      .filter((name) => {
        const lower = name.toLowerCase();
        return lower.endsWith('/affinity.json') && lower.startsWith('nesso/');
      })
      .sort((a, b) => {
        const aCanonical = a.toLowerCase() === 'nesso/affinity.json' ? 0 : 1;
        const bCanonical = b.toLowerCase() === 'nesso/affinity.json' ? 0 : 1;
        return aCanonical - bCanonical || a.length - b.length;
      });
    const screening = await readZipJson(zip, 'nesso/screening.json');
    const bestAffinity = await readZipJson(zip, affinityCandidates[0] || null);
    const affinity = screening || bestAffinity;
    if (!affinity) return null;
    const manifest = await readZipJson(zip, 'nesso/manifest.json');
    const confidence: Record<string, unknown> = {
      backend: 'nesso',
      model: 'Nesso-1',
      structure_available: false,
      ...(manifest && typeof manifest.seed === 'number' ? { seed: manifest.seed } : {}),
      ...(manifest && manifest.ligand_chain_id ? { ligand_chain_id: manifest.ligand_chain_id } : {}),
      ...(manifest && Array.isArray(manifest.target_chain_ids) ? { target_chain_ids: manifest.target_chain_ids } : {})
    };
    return {
      structureText: '',
      structureFormat: 'cif',
      structureName: '',
      confidence,
      affinity
    };
  }
  const preferredStructureFile = findStructureFileByName(names, preferredStructureName);
  if (preferredStructureName && !preferredStructureFile) {
    throw new Error(`Requested structure file was not found in result archive: ${preferredStructureName}`);
  }
  const preferredProtenixConfidence = preferredStructureFile && isProtenix
    ? resolveProtenixConfidenceForStructure(names, preferredStructureFile)
    : null;
  const preferredBoltzConfidence = preferredStructureFile && !isAf3 && !isProtenix
    ? resolveBoltzConfidenceForStructure(names, preferredStructureFile)
    : null;
  const protenixSelection = !preferredStructureFile && isProtenix ? await chooseBestProtenixStructureAndConfidence(zip, names) : null;
  const boltzSelection = !preferredStructureFile && !isAf3 && !isProtenix ? await chooseBestBoltzStructureAndConfidence(zip, names) : null;

  const structureFile = preferredStructureFile || (isAf3
    ? chooseBestAf3StructureFile(names)
    : isProtenix
      ? protenixSelection?.structureFile || null
      : boltzSelection?.structureFile || null);
  if (!structureFile) return null;
  const structureFormat: 'cif' | 'pdb' = getBaseName(structureFile).toLowerCase().endsWith('.pdb') ? 'pdb' : 'cif';

  const structureTextRaw = await zip.file(structureFile)?.async('text');
  if (!structureTextRaw) return null;
  let structureText = structureTextRaw;

  let confidence: Record<string, unknown> = {};
  let affinity: Record<string, unknown> = {};

  if (isAf3) {
    const summaryCandidates = names.filter((name) => {
      const lower = name.toLowerCase();
      return lower.endsWith('.json') && lower.includes('af3/output/') && lower.includes('summary_confidences');
    });
    const confCandidates = names.filter((name) => {
      const lower = name.toLowerCase();
      return lower.endsWith('.json') && lower.includes('af3/output/') && getBaseName(lower) === 'confidences.json';
    });

    const summaryPath = choosePreferredPath(summaryCandidates);
    const confidencesPath = choosePreferredPath(confCandidates);
    const summary = await readZipJson(zip, summaryPath);
    const confidencesRaw = await readZipJson(zip, confidencesPath);

    if (summary) confidence = { ...summary };

    await attachPaeMatrixFromFullData(zip, names, confidence);

    const af3Metrics: Record<string, unknown> = {};
    if (confidencesRaw) {
      const atomPlddtsRaw = confidencesRaw.atom_plddts;
      if (Array.isArray(atomPlddtsRaw)) {
        // 保持与原子的位置对齐：非有限值记 0 而不是压缩数组——压缩会让
        // 之后所有原子的 B-factor 整体错位。
        const atomPlddts = atomPlddtsRaw.map((value) =>
          typeof value === 'number' && Number.isFinite(value) ? value : 0
        );
        const finitePlddts = atomPlddtsRaw.filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
        const avgPlddt = mean(finitePlddts);
        if (avgPlddt !== null) {
          af3Metrics.complex_plddt = avgPlddt;
        }
        if (atomPlddts.length > 0 && finitePlddts.length > 0) {
          structureText = applyAtomPlddtToStructure(structureText, structureFormat, atomPlddts);
        }
      }
      if (structureFormat === 'cif') {
        // AF3 CIF can miss `_ma_qa_metric_local`; synthesize it from B-factor pLDDT values for Mol* AF coloring.
        structureText = ensureCifHasMaQaMetricLocal(structureText);
      }

      const paeValues = flattenNumberMatrix(confidencesRaw.pae);
      const avgPae = mean(paeValues);
      if (avgPae !== null) {
        af3Metrics.complex_pde = avgPae;
      }
    }

    const ptm = summary ? toFiniteNumber(summary.ptm) : null;
    if (ptm !== null) af3Metrics.ptm = ptm;

    const rankingScore = summary ? toFiniteNumber(summary.ranking_score) : null;
    if (rankingScore !== null) af3Metrics.ranking_score = rankingScore;

    const fractionDisordered = summary ? toFiniteNumber(summary.fraction_disordered) : null;
    if (fractionDisordered !== null) af3Metrics.fraction_disordered = fractionDisordered;

    const chainPairIptm = summary?.chain_pair_iptm;
    if (Array.isArray(chainPairIptm) && chainPairIptm.length > 0 && Array.isArray(chainPairIptm[0])) {
      af3Metrics.chain_pair_iptm = chainPairIptm;
    }

    const iptm = summary ? toFiniteNumber(summary.iptm) : null;
    if (iptm !== null) {
      af3Metrics.iptm = iptm;
    }

    // AF3 exposes PAE only as the per-chain-pair `chain_pair_pae_min` matrix; derive a single
    // summary (min off-diagonal = the tightest inter-chain expected alignment error, in Å) so
    // the "PAE (A)" metric has a value, matching how the backend summarizes pair PAE.
    const chainPairPaeMin = summary?.chain_pair_pae_min;
    if (Array.isArray(chainPairPaeMin) && chainPairPaeMin.length > 0) {
      let paeBest: number | null = null;
      for (let i = 0; i < chainPairPaeMin.length; i += 1) {
        const row = chainPairPaeMin[i];
        if (!Array.isArray(row)) continue;
        for (let j = 0; j < row.length; j += 1) {
          if (i === j) continue;
          const value = toFiniteNumber(row[j]);
          if (value === null) continue;
          if (paeBest === null || value < paeBest) paeBest = value;
        }
      }
      if (paeBest !== null) {
        af3Metrics.complex_pae = paeBest;
        af3Metrics.pae = paeBest;
      }
    }

    confidence = {
      ...confidence,
      ...af3Metrics,
      backend: 'alphafold3'
    };
  } else {
    const confFile = isProtenix
      ? preferredProtenixConfidence || protenixSelection?.confidenceFile || null
      : preferredBoltzConfidence || boltzSelection?.confidenceFile || null;
    const confidenceBackend = isEsMfold2 ? 'esmfold2' : isProtenix ? 'protenix' : 'boltz';
    const parsedConfidence = await readZipJson(zip, confFile);
    if (parsedConfidence) {
      confidence = compactConfidenceForStorage({
        ...parsedConfidence,
        backend: confidenceBackend
      }, { preservePeptideCandidateStructureText });
    } else {
      confidence = {
        backend: confidenceBackend
      };
    }
    if (isProtenix) {
      const rfd4Consistency = await readZipJson(zip, 'mol1/rfd4_consistency.json');
      if (rfd4Consistency && typeof rfd4Consistency === 'object' && !Array.isArray(rfd4Consistency)) {
        confidence = { ...confidence, rfd4_consistency: rfd4Consistency };
      }
      await attachPaeMatrixFromFullData(zip, names, confidence);
      // Server-extracted metrics baked into the prebuilt view archive;
      // original archives fall back to the full_data extraction above.
      const compactName = names.find((n) => getBaseName(n).toLowerCase() === 'compact_metrics.json');
      const compactMetrics = compactName ? await readZipJson(zip, compactName) : null;
      if (compactMetrics && typeof compactMetrics === 'object' && !Array.isArray(compactMetrics)) {
        confidence = { ...confidence, ...(compactMetrics as Record<string, unknown>) };
      }
      const raw = confidence as Record<string, unknown>;
      const paeScalar =
        toFiniteNumber(raw.complex_pde) ??
        toFiniteNumber(raw.complex_pae) ??
        toFiniteNumber(raw.gpde) ??
        toFiniteNumber(raw.pae);
      if (paeScalar !== null) {
        confidence = {
          ...confidence,
          complex_pde: paeScalar,
          complex_pae: paeScalar,
          pae: paeScalar
        };
      }
      const chainPairGpde = raw.chain_pair_gpde;
      if (Array.isArray(chainPairGpde) && !Array.isArray(raw.chain_pair_pae)) {
        confidence = {
          ...confidence,
          chain_pair_pae: chainPairGpde
        };
      }
    }
  }

  const ipsaeFile = names
    .filter((name) => name.toLowerCase().endsWith('.json') && name.toLowerCase().endsWith('best_ipsae.json'))
    .sort((a, b) => a.length - b.length)[0];
  const parsedIpsae = await readZipJson(zip, ipsaeFile || null);
  if (parsedIpsae && typeof parsedIpsae === 'object' && !Array.isArray(parsedIpsae)) {
    confidence = {
      ...confidence,
      ...(parsedIpsae as Record<string, unknown>)
    };
  }

  // best_ipsae 先合并；视图归档的 compact 指标（服务端提取）始终最终权威
  const compactName = names.find((n) => getBaseName(n).toLowerCase() === 'compact_metrics.json');
  const compactMetrics = compactName ? await readZipJson(zip, compactName) : null;
  if (compactMetrics && typeof compactMetrics === 'object' && !Array.isArray(compactMetrics)) {
    confidence = { ...confidence, ...(compactMetrics as Record<string, unknown>) };
  }

  const confidenceRecord = confidence as Record<string, unknown>;
  const existingLigandAtomPlddtsFlat = normalizeLigandAtomPlddts(toFiniteNumberArray(confidenceRecord.ligand_atom_plddts));
  const existingLigandAtomPlddtsByChainRaw = normalizeLigandAtomPlddtsByChain(confidenceRecord.ligand_atom_plddts_by_chain);
  const existingLigandAtomPlddtsByChainAndNameRaw = normalizeLigandAtomPlddtsByChainAndName(
    confidenceRecord.ligand_atom_plddts_by_chain_and_name
  );
  const existingLigandAtomNameKeys = normalizeLigandAtomNameKeys(confidenceRecord.ligand_atom_name_keys);
  const existingLigandAtomNameKeysByChainRaw = normalizeLigandAtomNameKeysByChain(confidenceRecord.ligand_atom_name_keys_by_chain);

  const existingLigandAtomPlddtsByChainAndName = selectLigandAtomPlddtsByChainAndName(
    confidenceRecord,
    existingLigandAtomPlddtsByChainAndNameRaw
  );
  const existingLigandAtomNameKeysByChain = selectLigandAtomNameKeysByChain(
    confidenceRecord,
    existingLigandAtomNameKeysByChainRaw
  );
  const alignedLigandAtomPlddtsByChain = buildLigandAtomPlddtsByChainFromNameMaps(
    existingLigandAtomPlddtsByChainAndName,
    existingLigandAtomNameKeysByChain,
    existingLigandAtomNameKeys
  );
  const existingLigandAtomPlddtsByChain = selectLigandAtomPlddtsByChain(confidenceRecord, {
    ...existingLigandAtomPlddtsByChainRaw,
    ...alignedLigandAtomPlddtsByChain
  });
  const existingLigandAtomPlddtsFromChainMap = pickFirstLigandAtomPlddts(existingLigandAtomPlddtsByChain);
  const existingLigandAtomPlddts =
    existingLigandAtomPlddtsFromChainMap.length > 0 ? existingLigandAtomPlddtsFromChainMap : existingLigandAtomPlddtsFlat;

  let ligandAtomPlddtsByChainForRender = existingLigandAtomPlddtsByChain;
  if (Object.keys(ligandAtomPlddtsByChainForRender).length === 0 && existingLigandAtomPlddts.length > 0) {
    const flatLigandChainId =
      readDeclaredLigandChainId(confidenceRecord)
      || inferSingleLigandChainIdFromStructure(structureText, structureFormat);
    if (flatLigandChainId) {
      ligandAtomPlddtsByChainForRender = {
        [flatLigandChainId]: existingLigandAtomPlddts
      };
    }
  }
  if (Object.keys(existingLigandAtomPlddtsByChainAndName).length > 0) {
    // Apply atom-level confidence to structure only when an atom-name map exists.
    // Writing by raw atom order can drift from aligned 2D confidence ordering.
    structureText = applyLigandAtomPlddtsByChainAndNameToStructure(
      structureText,
      structureFormat,
      existingLigandAtomPlddtsByChainAndName
    );
  }
  if (isProtenix && structureFormat === 'cif') {
    // Keep Protenix rendering aligned with AF3/Boltz2 AlphaFold palette requirements.
    structureText = ensureStructureConfidenceColoringData(structureText, structureFormat, 'protenix');
  }
  const extractedLigandAtomPlddtsByChain =
    Object.keys(ligandAtomPlddtsByChainForRender).length > 0
      ? ligandAtomPlddtsByChainForRender
      : extractLigandAtomPlddtsByChainFromStructure(structureText, structureFormat);
  const extractedLigandAtomPlddts =
    existingLigandAtomPlddts.length > 0
      ? existingLigandAtomPlddts
      : pickFirstLigandAtomPlddts(extractedLigandAtomPlddtsByChain);
  const residuePlddtByChainCandidates: unknown[] = [
    (confidence as Record<string, unknown>).residue_plddt_by_chain,
    (confidence as Record<string, unknown>).chain_residue_plddt,
    (confidence as Record<string, unknown>).chain_plddt,
    (confidence as Record<string, unknown>).chain_plddts
  ];
  let existingResiduePlddtByChain: Record<string, number[]> = {};
  for (const candidate of residuePlddtByChainCandidates) {
    const parsed = normalizeResiduePlddtsByChain(candidate);
    if (Object.keys(parsed).length > 0) {
      existingResiduePlddtByChain = parsed;
      break;
    }
  }
  const extractedResiduePlddtByChain =
    Object.keys(existingResiduePlddtByChain).length > 0
      ? existingResiduePlddtByChain
      : extractResiduePlddtsByChainFromStructure(structureText, structureFormat);
  const chainMeanPlddt = extractChainMeanPlddtFromStructure(structureText, structureFormat);
  if (Object.keys(extractedLigandAtomPlddtsByChain).length > 0) {
    confidence = {
      ...confidence,
      ligand_atom_plddts_by_chain: extractedLigandAtomPlddtsByChain
    };
  }
  if (extractedLigandAtomPlddts.length > 0) {
    confidence = {
      ...confidence,
      ligand_atom_plddts: extractedLigandAtomPlddts
    };
  }
  if (Object.keys(chainMeanPlddt).length > 0) {
    confidence = {
      ...confidence,
      chain_mean_plddt: chainMeanPlddt
    };
  }
  const moleculeResidues = await readMoleculeResidues(zip);
  const residuePlddtByChain = { ...extractedResiduePlddtByChain };
  for (const [chainId, sizes] of Object.entries(moleculeResidues)) {
    const residueMeans = residueMeansFromAtomPlddts(extractedLigandAtomPlddtsByChain[chainId] || [], sizes);
    if (residueMeans.length > 0) {
      residuePlddtByChain[chainId] = residueMeans;
    }
  }
  if (Object.keys(residuePlddtByChain).length > 0) {
    confidence = {
      ...confidence,
      residue_plddt_by_chain: residuePlddtByChain
    };
  }
  const peptideDesignCandidates = await parsePeptideDesignCandidatesFromBundle(zip, names, { preservePeptideCandidateStructureText });
  if (peptideDesignCandidates.length > 0) {
    const confidenceRecordLocal = confidence as Record<string, unknown>;
    const existingPeptideDesign =
      confidenceRecordLocal.peptide_design &&
      typeof confidenceRecordLocal.peptide_design === 'object' &&
      !Array.isArray(confidenceRecordLocal.peptide_design)
        ? (confidenceRecordLocal.peptide_design as Record<string, unknown>)
        : {};
    confidence = {
      ...confidence,
      peptide_design: {
        ...existingPeptideDesign,
        best_sequences: peptideDesignCandidates,
        candidate_count: peptideDesignCandidates.length
      },
      best_sequences: peptideDesignCandidates
    };
    // Promote best candidate metrics to top-level confidence when absent.
    const bestCandidate = peptideDesignCandidates.reduce(
      (best, item) => {
        const rank = typeof item.rank === 'number' ? item.rank : Number.POSITIVE_INFINITY;
        const bestRank = typeof best?.rank === 'number' ? best.rank : Number.POSITIVE_INFINITY;
        return rank < bestRank ? item : best;
      },
      peptideDesignCandidates[0]
    );
    const cl = confidence as Record<string, unknown>;
    if (bestCandidate) {
      const promoteIfAbsent = (key: string, value: unknown) => {
        if (value !== null && value !== undefined && (cl[key] === null || cl[key] === undefined)) {
          cl[key] = value;
        }
      };
      promoteIfAbsent('iptm', bestCandidate.iptm);
      promoteIfAbsent('pair_iptm', bestCandidate.pair_iptm);
      promoteIfAbsent('pair_iptm_target_binder', bestCandidate.pair_iptm_target_binder);
      promoteIfAbsent('interface_metric', bestCandidate.interface_metric);
      promoteIfAbsent('interface_metric_label', bestCandidate.interface_metric_label);
      promoteIfAbsent('plddt', bestCandidate.plddt);
      promoteIfAbsent('binder_chain_id', bestCandidate.binder_chain_id);
      promoteIfAbsent('target_chain_id', bestCandidate.target_chain_id);
    }
  }
  confidence = compactConfidenceForStorage(confidence, { preservePeptideCandidateStructureText });

  const affinityFile = names
    .filter((name) => name.toLowerCase().endsWith('.json') && name.toLowerCase().includes('affinity'))
    .sort((a, b) => a.length - b.length)[0];
  const parsedAffinity = await readZipJson(zip, affinityFile || null);
  if (parsedAffinity) affinity = parsedAffinity;

  // Boltz2Score interaction analysis rides inside the affinity record so it
  // flows through existing task/project persistence without schema changes.
  const interactionsFile = names
    .filter((name) => name.toLowerCase().endsWith('.json') && name.toLowerCase().endsWith('best_interactions.json'))
    .sort((a, b) => a.length - b.length)[0];
  const parsedInteractions = await readZipJson(zip, interactionsFile || null);
  if (parsedInteractions && typeof parsedInteractions === 'object' && !Array.isArray(parsedInteractions)) {
    affinity = { ...affinity, interactions: parsedInteractions };
  }

  const structureName = getBaseName(structureFile);
  return {
    structureText,
    structureFormat,
    structureName,
    confidence,
    affinity
  };
}


