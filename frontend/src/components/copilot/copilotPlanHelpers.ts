import { ENGINES } from '../../config/engineCapabilities';
import type { CopilotPlanAction } from '../../types/models';

export const ARGUMENT_LABELS: Record<string, string> = {
  smiles: 'SMILES',
  structureUrl: 'Structure',
  sequence: 'Sequence',
  accession: 'Accession',
  cid: 'CID',
  projectId: 'Project',
  projectName: 'Project',
  taskRowId: 'Task',
  taskName: 'Task',
  components: 'Components',
  screeningCompounds: 'Library',
  metadataPatch: 'Changes',
  parameterPatch: 'Parameters',
};

export const TRIVIAL_ARGUMENT_KEYS = new Set([
  'create',
  'activityFilter',
  'workflowFilter',
  'sortBy',
  'backendFilter',
  'typeFilter',
  'stateFilter',
  'search',
  'pageSize',
  'updatedWithinDays',
  'minTaskCount',
]);

export interface ActionSummaryEntry {
  label: string;
  value: string;
}

const ENGINE_FRIENDLY_LABELS: Record<string, string> = Object.fromEntries(
  Object.entries(ENGINES).map(([id, engine]) => [id, engine.label])
);

const FRIENDLY_PARAM_LABELS: Record<string, string> = {
  ...ENGINE_FRIENDLY_LABELS,
  backend: '',
  peptideChirality: 'Chirality',
  peptideDockingMode: 'Receptor',
  d: 'D-peptide',
  l: 'L-peptide',
  peptideDesignMode: 'Mode',
  peptideOralDelivery: 'Permeability',
  peptideSolubility: 'Solubility',
  linear: 'Linear',
  cyclic: 'Cyclic',
  bicyclic: 'Bicyclic',
  peptideStructureMode: 'Structure',
  auto: 'Auto',
  helix: 'Helix',
  hairpin: 'Hairpin',
  strand_loop: 'Strand-loop',
};

export function planActionKey(action: CopilotPlanAction): string {
  const planId = String(action.plan_id || '').trim();
  const operationId = String(action.operation_id || '').trim();
  return planId && operationId ? `${planId}:${operationId}` : '';
}

export function formatActionSummary(action: CopilotPlanAction): ActionSummaryEntry[] {
  const args = action.arguments;
  if (!args || typeof args !== 'object') return [];
  const rows: ActionSummaryEntry[] = [];
  const seenLabels = new Set<string>();
  for (const [key, value] of Object.entries(args)) {
    if (TRIVIAL_ARGUMENT_KEYS.has(key)) continue;
    const label = ARGUMENT_LABELS[key];
    if (!label) continue;
    let text: string;
    if (typeof value === 'string') {
      text = value.trim();
    } else if (typeof value === 'number' || typeof value === 'boolean') {
      text = String(value);
    } else if (Array.isArray(value)) {
      text = `${value.length} item${value.length === 1 ? '' : 's'}`;
    } else if (value && typeof value === 'object') {
      const FRIENDLY = FRIENDLY_PARAM_LABELS;
      const parts = Object.entries(value as Record<string, unknown>).map(([k, v]) => {
        const kl = k.replace(/_/g, '');
        const labelEntry = Object.prototype.hasOwnProperty.call(FRIENDLY, k) ? FRIENDLY[k]
          : Object.prototype.hasOwnProperty.call(FRIENDLY, kl) ? FRIENDLY[kl] : k;
        const vl = typeof v === 'string' && Object.prototype.hasOwnProperty.call(FRIENDLY, v)
          ? FRIENDLY[v]
          : String(v);
        return labelEntry === '' || labelEntry === undefined ? vl : `${labelEntry}: ${vl}`;
      });
      text = parts.filter(Boolean).join(', ') || '{}';
    } else {
      continue;
    }
    if (!text) continue;
    const display = text.length > 64 ? `${text.slice(0, 61)}...` : text;
    if (seenLabels.has(label)) continue;
    seenLabels.add(label);
    rows.push({ label, value: display });
  }
  return rows;
}

