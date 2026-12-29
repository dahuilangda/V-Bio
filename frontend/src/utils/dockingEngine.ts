import type { InputComponent, ProteinTemplateUpload } from '../types/models';
import { PEPTIDE_DESIGNED_LIGAND_TOKEN } from './projectInputs';
import { assignChainIdsForComponents } from './chainAssignments';

export const DOCKING_ENGINE_ID = 'protenix2dock';

export const DOCKING_ENGINE_REQUIRES_TEMPLATE =
  'Protenix2Dock needs a target structure. Upload a PDB/mmCIF file or use a Protenix or AlphaFold3 prediction as the template.';

export function dockingModeReasons(chainCount: number, templateCount: number, hasPocket: boolean) {
  const docking = !templateCount ? 'upload a receptor' : chainCount - templateCount !== 1 ? 'leave one peptide untemplated' : '';
  const score = hasPocket ? 'remove pocket constraints' : chainCount < 2 || templateCount !== chainCount ? 'upload every chain' : '';
  return { fixed: docking, fit: docking, score };
}

export function designedPeptideComponentId(
  components: InputComponent[],
  binder: string | null | undefined
): string | null {
  const token = String(binder || '').trim();
  if (!token || token === PEPTIDE_DESIGNED_LIGAND_TOKEN) return null;
  const assignments = assignChainIdsForComponents(components);
  const index = assignments.findIndex((chainIds) => chainIds.includes(token));
  return index >= 0 ? components[index]?.id || null : null;
}

export function hasTemplatedReceptorChain(
  components: InputComponent[],
  proteinTemplates: Record<string, ProteinTemplateUpload>,
  binder: string | null | undefined
): boolean {
  const designedPeptideId = designedPeptideComponentId(components, binder);
  return components.some((component) => {
    if (component.type !== 'protein' || component.id === designedPeptideId) return false;
    return Boolean(proteinTemplates[component.id]?.content?.trim());
  });
}

export function dockingEngineAvailable(
  components: InputComponent[],
  proteinTemplates: Record<string, ProteinTemplateUpload>,
  binder: string | null | undefined
): boolean {
  return hasTemplatedReceptorChain(components, proteinTemplates, binder);
}

export const NON_DOCKING_ENGINE_PREFERENCE = ['protenix', 'alphafold3', 'mol1', 'esmfold2'];

export function replacementEngine(options: Array<{ value: string }>): string | null {
  const available = new Set(options.filter((option) => option.value !== DOCKING_ENGINE_ID).map((o) => o.value));
  if (available.size === 0) return null;
  const preferred = NON_DOCKING_ENGINE_PREFERENCE.find((id) => available.has(id));
  return preferred ?? [...available][0];
}
