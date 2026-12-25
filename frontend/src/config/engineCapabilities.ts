import matrix from '../../../configs/engine_capabilities.json';
import type { PredictionConstraintType } from '../types/models';

export type WorkflowKey =
  | 'prediction'
  | 'peptide_design'
  | 'virtual_screening'
  | 'lead_optimization'
  | 'affinity';

export type Chirality = 'l' | 'd';
export type DesignMode = 'linear' | 'cyclic' | 'bicyclic';

export type PeptideRole = 'design' | 'score';

export type DesignRequirement = 'target_structure' | 'seed' | 'pocket' | 'length_window';

export type DesignObjectives = 'shape' | 'rank';

export interface EngineFeatures {
  pocket: boolean;
  custom_ccd: boolean;
  msa: boolean;
  ncaa: boolean;
  cyclic: boolean;
  template: boolean;
  affinity: 'native' | 'postprocess' | 'none';
}

export interface EngineModificationSupport {
  standard_ccd: boolean;
  custom_residue_upload: boolean;
}

export interface EngineCapability {
  label: string;
  status: 'active' | 'deprecated';
  workflows: WorkflowKey[];
  chirality: Chirality[];
  design_modes: DesignMode[];
  peptide_roles?: PeptideRole[];
  design_requirements?: Partial<Record<DesignMode, DesignRequirement[]>>;
  design_objectives?: DesignObjectives;
  constraints?: Record<string, string>;
  features: EngineFeatures;
  modification_support?: EngineModificationSupport;
  workflow_overrides?: Partial<Record<WorkflowKey, Partial<Pick<EngineCapability, 'constraints' | 'features' | 'modification_support'>>>>;
}

export const ENGINES = matrix.engines as Record<string, EngineCapability>;

export const ALL_CONSTRAINT_TYPES: PredictionConstraintType[] = ['contact', 'bond', 'pocket'];

export function engineCapability(backend: string, workflow?: WorkflowKey): EngineCapability | undefined {
  const base = ENGINES[backend];
  if (!base) return undefined;
  const override = workflow ? base.workflow_overrides?.[workflow] : undefined;
  return override ? { ...base, ...override } : base;
}

export function backendLabel(backend: string): string {
  const key = backend.trim().toLowerCase();
  return ENGINES[key]?.label || key.toUpperCase() || 'Unknown';
}

export function activeEngineIds(): string[] {
  return Object.entries(ENGINES)
    .filter(([, engine]) => engine.status === 'active')
    .map(([id]) => id);
}

export function engineShapesDesignObjectives(backend: string): boolean {
  return engineCapability(backend, 'peptide_design')?.design_objectives === 'shape';
}

export interface EngineOption {
  value: string;
  label: string;
}

export function engineOptionsFor(options: {
  workflow: WorkflowKey;
  chirality?: Chirality;
  designMode?: DesignMode;
}): EngineOption[] {
  return Object.entries(ENGINES)
    .filter(([, engine]) => {
      if (engine.status !== 'active') return false;
      if (!engine.workflows.includes(options.workflow)) return false;
      if (options.chirality && engine.chirality.length > 0
        && !engine.chirality.includes(options.chirality)) return false;
      if (options.designMode && engine.design_modes.length > 0
        && !engine.design_modes.includes(options.designMode)) return false;
      return true;
    })
    .map(([id, engine]) => ({ value: id, label: engine.label }));
}

export function peptideEngineOptionsFor(options: {
  role: PeptideRole;
  chirality: Chirality;
  designMode: DesignMode;
}): EngineOption[] {
  return Object.entries(ENGINES)
    .filter(([, engine]) => {
      if (engine.status !== 'active') return false;
      if (!engine.workflows.includes('peptide_design')) return false;
      if (!(engine.peptide_roles || []).includes(options.role)) return false;
      if (engine.chirality.length > 0 && !engine.chirality.includes(options.chirality)) return false;
      if (engine.design_modes.length > 0 && !engine.design_modes.includes(options.designMode)) return false;
      return true;
    })
    .map(([id, engine]) => ({ value: id, label: engine.label }));
}

export function engineSupportsChirality(backend: string, chirality: 'l' | 'd'): boolean {
  return (ENGINES[backend]?.chirality || []).includes(chirality) === true;
}

export function engineSupportsPeptideRole(backend: string, role: PeptideRole): boolean {
  return (ENGINES[backend]?.peptide_roles || []).includes(role) === true;
}

export function engineSupportsDesignMode(backend: string, mode: DesignMode): boolean {
  return ENGINES[backend]?.design_modes.includes(mode) === true;
}

export function engineSupportsFeature(
  backend: string, feature: keyof EngineFeatures, workflow?: WorkflowKey
): boolean {
  const value = engineCapability(backend, workflow)?.features?.[feature];
  if (typeof value === 'string') {
    const trimmed = value.trim().toLowerCase();
    return Boolean(trimmed) && trimmed !== 'none';
  }
  return Boolean(value);
}

export function allowedConstraintTypesFor(backend: string, workflow?: WorkflowKey): PredictionConstraintType[] {
  const constraints = engineCapability(backend, workflow)?.constraints;
  return constraints ? ALL_CONSTRAINT_TYPES.filter((kind) => kind in constraints) : [];
}
