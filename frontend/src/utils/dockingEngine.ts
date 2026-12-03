import type { InputComponent, ProteinTemplateUpload } from '../types/models';
import { PEPTIDE_DESIGNED_LIGAND_TOKEN } from './projectInputs';
import { assignChainIdsForComponents } from './chainAssignments';

export const DOCKING_ENGINE_ID = 'protenix2dock';

export const DOCKING_ENGINE_REQUIRES_TEMPLATE =
  'Protenix2Dock needs a receptor chain with a structure template. Upload one or pick Protenix / AlphaFold3.';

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
