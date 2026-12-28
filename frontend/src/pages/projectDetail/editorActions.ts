import type { PeptideDockingMode } from '../../types/models';
import type { Dispatch, SetStateAction } from 'react';
import type { MolstarResiduePick } from '../../components/project/MolstarViewer';
import type { AffinityDockPocket, InputComponent, PeptideFixedModification, PeptideResiduePoolSelection, PredictionConstraint, PredictionOptions } from '../../types/models';
import type { ProteinTemplateUpload } from '../../types/models';
import { PEPTIDE_DESIGNED_LIGAND_TOKEN } from '../../utils/projectInputs';
import {
  ORAL_DELIVERY_BICYCLIC_MIN_LENGTH,
  ORAL_DELIVERY_MIN_LENGTH,
  oralDeliveryLength,
  oralDeliveryLengthWindow
} from '../../utils/peptideOralDelivery';
import { limitTaskSummary } from '../../utils/taskMetadata';
import { engineShapesDesignObjectives } from '../../config/engineCapabilities';
import { normalizePredictionBackend } from './projectDraftUtils';
import type { CysLayoutMode, CysLayoutParams } from '../../utils/peptideCysLayout';
import { convertLayoutParams } from '../../utils/peptideCysLayout';

interface DraftLike {
  backend: string;
  inputConfig: {
    version: number;
    components: InputComponent[];
    constraints: PredictionConstraint[];
    properties: {
      affinity: boolean;
      target?: string | null;
      ligand?: string | null;
      binder?: string | null;
    };
    options?: PredictionOptions;
  };
}

function patchDraftOptions<TDraft extends DraftLike>(
  setDraft: Dispatch<SetStateAction<TDraft | null>>,
  patch: (options: NonNullable<DraftLike['inputConfig']['options']>) => NonNullable<DraftLike['inputConfig']['options']>
): void {
  setDraft((d) =>
    d
      ? {
          ...d,
          inputConfig: {
            ...d.inputConfig,
            options: patch(d.inputConfig.options ?? { seed: null })
          }
        }
      : d
  );
}

function clampInteger(value: number, minValue: number, maxValue: number, fallback: number): number {
  const numeric = Number(value);
  const floored = Number.isFinite(numeric) ? Math.floor(numeric) : fallback;
  return Math.max(minValue, Math.min(maxValue, floored));
}

function normalizeBicyclicPositions(options: NonNullable<DraftLike['inputConfig']['options']>): Pick<
  NonNullable<DraftLike['inputConfig']['options']>,
  'peptideBicyclicCys1Pos' | 'peptideBicyclicCys2Pos' | 'peptideBicyclicCys3Pos'
> {
  const binderLength = Math.max(
    8,
    Math.floor(Number(options.peptideBinderLength ?? options.peptideLengthMax) || 15)
  );
  const fixTerminal = options.peptideBicyclicFixTerminalCys !== false;
  const cys1Pos = clampInteger(Number(options.peptideBicyclicCys1Pos), 1, Math.max(1, binderLength - 2), 3);
  const cys2Upper = fixTerminal ? Math.max(1, binderLength - 2) : Math.max(1, binderLength - 1);
  const cys2Pos = clampInteger(Number(options.peptideBicyclicCys2Pos), 1, cys2Upper, Math.floor(binderLength / 2));
  const cys3Pos = fixTerminal
    ? binderLength
    : clampInteger(Number(options.peptideBicyclicCys3Pos), 1, binderLength, binderLength);

  return {
    peptideBicyclicCys1Pos: cys1Pos,
    peptideBicyclicCys2Pos: cys2Pos,
    peptideBicyclicCys3Pos: cys3Pos
  };
}

const PEPTIDE_INITIAL_SEQUENCE_CHARS = new Set([
  'A',
  'R',
  'N',
  'D',
  'C',
  'Q',
  'E',
  'G',
  'H',
  'I',
  'L',
  'K',
  'M',
  'F',
  'P',
  'S',
  'T',
  'W',
  'Y',
  'V'
]);

const PEPTIDE_MASK_CHARS = new Set([...Array.from(PEPTIDE_INITIAL_SEQUENCE_CHARS), 'X']);

function normalizePeptideInitialSequence(value: unknown, binderLength: number): string {
  if (typeof value !== 'string') return '';
  return value
    .replace(/[\s_-]/g, '')
    .toUpperCase()
    .split('')
    .filter((char) => PEPTIDE_INITIAL_SEQUENCE_CHARS.has(char))
    .join('')
    .slice(0, Math.max(0, binderLength));
}

function normalizePeptideMask(value: unknown, binderLength: number): string {
  const cleaned =
    typeof value === 'string'
      ? value
          .replace(/[\s_-]/g, '')
          .toUpperCase()
          .split('')
          .filter((char) => PEPTIDE_MASK_CHARS.has(char))
          .join('')
      : '';
  if (binderLength <= 0) return '';
  if (!cleaned) return 'X'.repeat(binderLength);
  return cleaned.slice(0, binderLength).padEnd(binderLength, 'X');
}

export function peptideEffectiveLength(options: Partial<PredictionOptions>): number {
  const rangeMax = Math.floor(Number(options.peptideLengthMax));
  return Number.isFinite(rangeMax) && rangeMax > 0
    ? rangeMax
    : Math.max(5, Math.floor(Number(options.peptideBinderLength) || 20));
}

function normalizePeptideInitializationOptions(
  options: NonNullable<DraftLike['inputConfig']['options']>
): Pick<NonNullable<DraftLike['inputConfig']['options']>, 'peptideUseInitialSequence' | 'peptideInitialSequence' | 'peptideSequenceMask'> {
  const binderLength = peptideEffectiveLength(options);
  return {
    peptideUseInitialSequence: options.peptideUseInitialSequence === true,
    peptideInitialSequence: normalizePeptideInitialSequence(options.peptideInitialSequence, binderLength),
    peptideSequenceMask: normalizePeptideMask(options.peptideSequenceMask, binderLength)
  };
}

function normalizePeptideBackendValue(
  value: unknown,
): 'boltz' | 'alphafold3' | 'protenix' | 'protenix2dock' | 'mol1' | 'esmfold2' | 'rfd4' {
  const normalized = normalizePredictionBackend(value);
  return normalized === 'nesso' ? 'boltz' : normalized;
}

function normalizePeptideModeValue(value: unknown): 'linear' | 'cyclic' | 'bicyclic' {
  const normalized = String(value || '').trim().toLowerCase();
  if (normalized === 'linear' || normalized === 'cyclic' || normalized === 'bicyclic') return normalized;
  return 'linear';
}

function withOralLengthWindow(options: NonNullable<DraftLike['inputConfig']['options']>): NonNullable<DraftLike['inputConfig']['options']> {
  if (options.peptideOralDelivery !== true || !engineShapesDesignObjectives(options.peptideProposerBackend || 'esm3')) return options;
  const floor = options.peptideDesignMode === 'bicyclic' ? ORAL_DELIVERY_BICYCLIC_MIN_LENGTH : ORAL_DELIVERY_MIN_LENGTH;
  const effective = peptideEffectiveLength(options);
  const window = oralDeliveryLengthWindow(options.peptideLengthMin ?? effective, effective, floor);
  return {
    ...options,
    peptideLengthMin: window.min,
    peptideLengthMax: window.max,
    ...(typeof options.peptideBinderLength === 'number'
      ? { peptideBinderLength: oralDeliveryLength(options.peptideBinderLength, true, floor) }
      : {})
  };
}

function countSelectedNonNaturalResidues(pool: PeptideResiduePoolSelection[] | undefined): number {
  if (!Array.isArray(pool)) return 0;
  return pool.filter((item) => item.kind !== 'natural').length;
}

function normalizePeptideNonNaturalRange(
  options: NonNullable<DraftLike['inputConfig']['options']>,
  pool: PeptideResiduePoolSelection[] = options.peptideResiduePool || []
): Pick<NonNullable<DraftLike['inputConfig']['options']>, 'peptideNonNaturalMin' | 'peptideNonNaturalMax'> {
  const binderLength = Math.max(1, peptideEffectiveLength(options));
  if (countSelectedNonNaturalResidues(pool) === 0) {
    return { peptideNonNaturalMin: 0, peptideNonNaturalMax: 0 };
  }
  const min = Math.max(0, Math.min(binderLength, Math.floor(Number(options.peptideNonNaturalMin) || 0)));
  const rawMax = Number(options.peptideNonNaturalMax);
  const maxFallback = Math.max(1, min);
  const max = Math.max(min, Math.min(binderLength, Math.floor(Number.isFinite(rawMax) ? rawMax : maxFallback)));
  return {
    peptideNonNaturalMin: min,
    peptideNonNaturalMax: options.peptideOralDelivery ? max : Math.max(1, max)
  };
}

function hasPeptideDesignOptions(options: NonNullable<DraftLike['inputConfig']['options']>): boolean {
  return (
    typeof options.peptideDesignMode === 'string' ||
    options.peptideBinderLength !== undefined ||
    options.peptideIterations !== undefined ||
    options.peptidePopulationSize !== undefined ||
    options.peptideEliteSize !== undefined ||
    options.peptideResiduePool !== undefined ||
    options.peptideNonNaturalMin !== undefined ||
    options.peptideNonNaturalMax !== undefined ||
    options.peptideUseInitialSequence !== undefined ||
    options.peptideInitialSequence !== undefined ||
    options.peptideSequenceMask !== undefined ||
    options.peptideBicyclicLinkerCcd !== undefined ||
    options.peptideBicyclicCysPositionMode !== undefined
  );
}

export function scrollToEditorBlockAction(elementId: string): void {
  window.setTimeout(() => {
    const target = document.getElementById(elementId);
    if (!target) return;
    const targetTop = target.getBoundingClientRect().top + window.scrollY - 132;
    window.scrollTo({ top: Math.max(0, targetTop), behavior: 'smooth' });
  }, 40);
}

export function jumpToComponentAction(params: {
  componentId: string;
  setWorkspaceTab: Dispatch<SetStateAction<'results' | 'basics' | 'components' | 'constraints'>>;
  setActiveComponentId: Dispatch<SetStateAction<string | null>>;
  normalizedDraftComponents: InputComponent[];
  setSidebarTypeOpen: Dispatch<SetStateAction<Record<InputComponent['type'], boolean>>>;
}): void {
  const { componentId, setWorkspaceTab, setActiveComponentId, normalizedDraftComponents, setSidebarTypeOpen } = params;
  setWorkspaceTab('components');
  setActiveComponentId(componentId);
  const targetType = normalizedDraftComponents.find((item) => item.id === componentId)?.type;
  if (targetType) {
    setSidebarTypeOpen((prev) => ({ ...prev, [targetType]: true }));
  }
  scrollToEditorBlockAction(`component-card-${componentId}`);
}

export function addComponentToDraftAction<TDraft extends DraftLike>(params: {
  type: InputComponent['type'];
  createInputComponent: (type: InputComponent['type']) => InputComponent;
  setWorkspaceTab: Dispatch<SetStateAction<'results' | 'basics' | 'components' | 'constraints'>>;
  setActiveComponentId: Dispatch<SetStateAction<string | null>>;
  setSidebarTypeOpen: Dispatch<SetStateAction<Record<InputComponent['type'], boolean>>>;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { type, createInputComponent, setWorkspaceTab, setActiveComponentId, setSidebarTypeOpen, setDraft } = params;
  const nextComponent = createInputComponent(type);
  setWorkspaceTab('components');
  setActiveComponentId(nextComponent.id);
  setSidebarTypeOpen((prev) => ({ ...prev, [type]: true }));
  setDraft((d) =>
    d
      ? {
          ...d,
          inputConfig: {
            ...d.inputConfig,
            version: 1,
            components: [...d.inputConfig.components, nextComponent],
          },
        }
      : d
  );
}

export function addConstraintFromSidebarAction<TDraft extends DraftLike>(params: {
  draft: TDraft | null;
  buildDefaultConstraint: (preferredType?: 'contact' | 'bond' | 'pocket') => PredictionConstraint;
  constraintsSupported: boolean;
  isBondOnlyBackend: boolean;
  setWorkspaceTab: Dispatch<SetStateAction<'results' | 'basics' | 'components' | 'constraints'>>;
  setSidebarConstraintsOpen: Dispatch<SetStateAction<boolean>>;
  setActiveConstraintId: Dispatch<SetStateAction<string | null>>;
  setSelectedContactConstraintIds: Dispatch<SetStateAction<string[]>>;
  constraintSelectionAnchorRef: { current: string | null };
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const {
    draft,
    buildDefaultConstraint,
    constraintsSupported,
    isBondOnlyBackend,
    setWorkspaceTab,
    setSidebarConstraintsOpen,
    setActiveConstraintId,
    setSelectedContactConstraintIds,
    constraintSelectionAnchorRef,
    setDraft,
  } = params;
  if (!draft || !constraintsSupported) return;
  const next = buildDefaultConstraint(isBondOnlyBackend ? 'bond' : undefined);
  setWorkspaceTab('constraints');
  setSidebarConstraintsOpen(true);
  setActiveConstraintId(next.id);
  if (next.type === 'contact') {
    setSelectedContactConstraintIds([next.id]);
    constraintSelectionAnchorRef.current = next.id;
  } else {
    setSelectedContactConstraintIds([]);
    constraintSelectionAnchorRef.current = null;
  }
  setDraft((prev) =>
    prev
      ? {
          ...prev,
          inputConfig: {
            ...prev.inputConfig,
            constraints: [...prev.inputConfig.constraints, next],
          },
        }
      : prev
  );
}

export function setAffinityEnabledFromWorkspaceAction<TDraft extends DraftLike>(params: {
  enabled: boolean;
  canEnableAffinityFromWorkspace: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { enabled, canEnableAffinityFromWorkspace, setDraft } = params;
  if (enabled && !canEnableAffinityFromWorkspace) return;
  setDraft((prev) =>
    prev
      ? {
          ...prev,
          inputConfig: {
            ...prev.inputConfig,
            properties: {
              ...prev.inputConfig.properties,
              affinity: enabled,
            },
          },
        }
      : prev
  );
}

export function setAffinityComponentFromWorkspaceAction<TDraft extends DraftLike>(params: {
  field: 'target' | 'ligand';
  componentId: string | null;
  workspaceTargetOptions: Array<{ componentId: string; chainId: string; isSmallMolecule?: boolean }>;
  workspaceLigandSelectableOptions: Array<{ componentId: string; chainId: string; isSmallMolecule?: boolean }>;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { field, componentId, workspaceTargetOptions, workspaceLigandSelectableOptions, setDraft } = params;
  const optionSource = field === 'target' ? workspaceTargetOptions : workspaceLigandSelectableOptions;
  const normalizedComponentId = String(componentId || '').trim();
  const isDesignedPeptideLigand = field === 'ligand' && normalizedComponentId === PEPTIDE_DESIGNED_LIGAND_TOKEN;
  const nextOption = optionSource.find((item) => item.componentId === normalizedComponentId) || null;
  const nextChain = isDesignedPeptideLigand ? PEPTIDE_DESIGNED_LIGAND_TOKEN : nextOption?.chainId || null;
  setDraft((prev) =>
    prev
      ? {
          ...prev,
          inputConfig: {
            ...prev.inputConfig,
            properties: {
              ...prev.inputConfig.properties,
              [field]: nextChain,
              binder: field === 'ligand' ? nextChain : prev.inputConfig.properties.binder,
              affinity:
                field === 'ligand' && nextOption && !nextOption.isSmallMolecule
                  ? false
                  : prev.inputConfig.properties.affinity,
            },
          },
        }
      : prev
  );
}

export function handleRuntimeBackendChangeAction<TDraft extends DraftLike>(params: {
  backend: string;
  isPeptideDesignWorkflow: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
  filterConstraintsByBackend: (constraints: PredictionConstraint[], backend: string) => PredictionConstraint[];
}): void {
  const { backend, isPeptideDesignWorkflow, setDraft, filterConstraintsByBackend } = params;
  setDraft((d) =>
    d
      ? (() => {
          const options = d.inputConfig.options ?? { seed: null };
          const shouldApplyPeptideBackendRules = isPeptideDesignWorkflow && hasPeptideDesignOptions(options);
          const nextBackend = shouldApplyPeptideBackendRules
            ? normalizePeptideBackendValue(backend)
            : normalizePredictionBackend(backend);
          const nextOptions = shouldApplyPeptideBackendRules
            ? (() => {
                const updatedOptions = {
                  ...options,
                  ...(nextBackend !== 'protenix2dock' ? { peptideDockingMode: 'fixed' as const } : {}),
                  peptideDesignMode: normalizePeptideModeValue(options.peptideDesignMode)
                };
                return {
                  ...updatedOptions,
                  ...normalizePeptideInitializationOptions(updatedOptions),
                  ...normalizeBicyclicPositions(updatedOptions),
                  ...normalizePeptideNonNaturalRange(updatedOptions)
                };
              })()
            : options;
          const deviceOptions = nextBackend === 'alphafold3' ? { lowVram: false } : {};
          const dockOptions =
            !isPeptideDesignWorkflow && options.affinityDockBlind && !['protenix', 'protenix2dock', 'p2d'].includes(nextBackend)
              ? { affinityDockBlind: false }
              : {};
          return {
            ...d,
            backend: nextBackend,
            inputConfig: {
              ...d.inputConfig,
              constraints: filterConstraintsByBackend(d.inputConfig.constraints, nextBackend),
              options: { ...nextOptions, ...deviceOptions, ...dockOptions },
            },
          };
        })()
      : d
  );
}

export function handleRuntimeSeedChangeAction<TDraft extends DraftLike>(params: {
  seed: number | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { seed, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    seed
  }));
}

export function handleRuntimeRfd4SpecChangeAction<TDraft extends DraftLike>(params: {
  value: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { value, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const spec = value.trim();
    if (!spec) {
      const { rfd4Spec: _dropped, ...rest } = options as typeof options & { rfd4Spec?: string };
      return rest;
    }
    return { ...options, rfd4Spec: spec };
  });
}

export function handleRuntimePeptidePocketFieldChangeAction<TDraft extends DraftLike>(params: {
  field: 'peptidePocketCenter' | 'peptidePocketResidues' | 'peptidePocketBox';
  value: string | number | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { field, value, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    [field]: value === '' || value === null ? undefined : value
  }));
}

export function handleRuntimeLeadOptOptionChangeAction<TDraft extends DraftLike>(params: {
  key: 'leadOptMode' | 'leadOptBackend' | 'leadOptRounds' | 'leadOptBudgetPerRound' | 'leadOptScaffoldHopRatio'
    | 'leadOptPocketCenter' | 'leadOptReferenceSmiles' | 'leadOptKeepFragmentSmiles' | 'leadOptEditAtomIndices';
  value: string | number | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { key, value, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    [key]: value === '' || value === null ? undefined : value
  }));
}

export function handleRuntimeLeadOptDockPocketChangeAction<TDraft extends DraftLike>(params: {
  pocket: AffinityDockPocket | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { pocket, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    leadOptDockPocket: pocket
  }));
}

export function handleRuntimePeptideDockPocketChangeAction<TDraft extends DraftLike>(params: {
  pocket: AffinityDockPocket | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { pocket, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideDockPocket: pocket
  }));
}

export function handleRuntimeLowVramChangeAction<TDraft extends DraftLike>(params: {
  lowVram: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { lowVram, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    lowVram
  }));
}

export function handleRuntimePeptideStructureUploadChangeAction<TDraft extends DraftLike>(params: {
  upload: { fileName: string; format: 'pdb' | 'cif'; content: string; chainId: string } | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { upload, setDraft } = params;
  setDraft((d) => {
    if (!d) return d;
    const options = d.inputConfig.options ?? { seed: null };
    const nextOptions = { ...options, peptideStructureUpload: upload };
    return {
      ...d,
      inputConfig: { ...d.inputConfig, options: nextOptions },
    };
  });
}

export function handleRuntimePeptideChiralityChangeAction<TDraft extends DraftLike>(params: {
  peptideChirality: 'l' | 'd';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideChirality, setDraft } = params;
  setDraft((d) => {
    if (!d) return d;
    const options = d.inputConfig.options ?? { seed: null };
    const nextOptions = {
      ...options,
      peptideChirality,
      ...(peptideChirality === 'd' ? { peptideOralDelivery: false } : { peptideDockingMode: 'fixed' as const })
    };
    return {
      ...d,
      inputConfig: { ...d.inputConfig, options: nextOptions },
    };
  });
}

export function handleRuntimePeptideDockingModeChangeAction<TDraft extends DraftLike>(params: {
  peptideDockingMode: PeptideDockingMode;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  patchDraftOptions(params.setDraft, (options) => ({
    ...options,
    peptideDockingMode: options.peptideChirality === 'd' ? params.peptideDockingMode : 'fixed'
  }));
}

export function handleRuntimePeptideStructureModeChangeAction<TDraft extends DraftLike>(params: {
  peptideStructureMode: 'auto' | 'helix' | 'hairpin' | 'strand_loop';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideStructureMode, setDraft } = params;
  setDraft((d) => {
    if (!d) return d;
    const options = d.inputConfig.options ?? { seed: null };
    const nextOptions = { ...options, peptideStructureMode };
    return {
      ...d,
      inputConfig: { ...d.inputConfig, options: nextOptions },
    };
  });
}

export function handleRuntimePeptideDesignModeChangeAction<TDraft extends DraftLike>(params: {
  peptideDesignMode: 'linear' | 'cyclic' | 'bicyclic';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideDesignMode, setDraft } = params;
  setDraft((d) => {
    if (!d) return d;
    const options = d.inputConfig.options ?? { seed: null };
    const minLength = peptideDesignMode === 'bicyclic' ? 8 : 5;
    const fallbackLength = peptideDesignMode === 'bicyclic' ? 15 : 20;
    const currentLength = Number(options.peptideBinderLength);
    const nextOptions = {
      ...options,
      peptideDesignMode,
      ...(peptideDesignMode === 'linear' ? { peptideOralDelivery: false, peptideSolubility: false } : {}),
      peptideBinderLength: Number.isFinite(currentLength)
        ? Math.max(minLength, Math.floor(currentLength))
        : fallbackLength
    };
    const windowedOptions = withOralLengthWindow(nextOptions);
    const normalizedOptions = {
      ...windowedOptions,
      ...normalizePeptideInitializationOptions(windowedOptions),
      ...normalizeBicyclicPositions(nextOptions),
      ...normalizePeptideNonNaturalRange(nextOptions)
    };
    const nextBackend = normalizePeptideBackendValue(d.backend);
    return {
      ...d,
      backend: nextBackend,
      inputConfig: {
        ...d.inputConfig,
        options: normalizedOptions
      }
    };
  });
}

export function handleRuntimePeptideBinderLengthChangeAction<TDraft extends DraftLike>(params: {
  peptideBinderLength: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBinderLength, setDraft } = params;
  const value = Math.max(5, Math.floor(Number(peptideBinderLength) || 20));
  patchDraftOptions(setDraft, (options): PredictionOptions => {
    const next: PredictionOptions = {
      ...options,
      peptideBinderLength: value
    };
    delete next.peptideLengthMin;
    delete next.peptideLengthMax;
    return next;
  });
}

export function handleRuntimePeptideLengthRangeAction<TDraft extends DraftLike>(params: {
  peptideLengthMin: number;
  peptideLengthMax: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideLengthMin, peptideLengthMax, setDraft } = params;
  const min = Math.max(5, Math.floor(Number(peptideLengthMin) || 8));
  const max = Math.max(min, Math.floor(Number(peptideLengthMax) || 25));
  patchDraftOptions(setDraft, (options): PredictionOptions => {
    const next: PredictionOptions = {
      ...options,
      peptideLengthMin: min,
      peptideLengthMax: max
    };
    if (min === max) {
      next.peptideBinderLength = min;
      delete next.peptideLengthMin;
      delete next.peptideLengthMax;
    } else {
      delete next.peptideBinderLength;
    }
    return next;
  });
}

export function handleRuntimePeptideUseInitialSequenceChangeAction<TDraft extends DraftLike>(params: {
  peptideUseInitialSequence: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideUseInitialSequence, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideUseInitialSequence
    };
    return {
      ...nextOptions,
      ...normalizePeptideInitializationOptions(nextOptions)
    };
  });
}

export function handleRuntimePeptideInitialSequenceChangeAction<TDraft extends DraftLike>(params: {
  peptideInitialSequence: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideInitialSequence, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideInitialSequence
    };
    return {
      ...nextOptions,
      ...normalizePeptideInitializationOptions(nextOptions)
    };
  });
}

export function handleRuntimePeptideSequenceMaskChangeAction<TDraft extends DraftLike>(params: {
  peptideSequenceMask: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideSequenceMask, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideSequenceMask
    };
    return {
      ...nextOptions,
      ...normalizePeptideInitializationOptions(nextOptions)
    };
  });
}

export function handleRuntimePeptideExcludedAasChangeAction<TDraft extends DraftLike>(params: {
  peptideExcludedAAs: string[];
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideExcludedAAs, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideExcludedAAs
  }));
}

export function handleRuntimePeptideFixedModificationsChangeAction<TDraft extends DraftLike>(params: {
  peptideFixedModifications: PeptideFixedModification[];
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideFixedModifications, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideFixedModifications
  }));
}

export function handleRuntimePeptideIterationsChangeAction<TDraft extends DraftLike>(params: {
  peptideIterations: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideIterations, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideIterations: Math.max(2, Math.min(100, Math.floor(Number(peptideIterations) || 12)))
  }));
}

export function handleRuntimePeptideProposerBackendChangeAction<TDraft extends DraftLike>(params: {
  peptideProposerBackend: 'esm3' | 'rfd4';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideProposerBackend, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    ...(peptideProposerBackend === 'rfd4' ? { peptideDockingMode: 'fixed' as const } : {}),
    peptideProposerBackend: peptideProposerBackend === 'rfd4' ? 'rfd4' : 'esm3'
  }));
}

export function handleRuntimePeptideScorerBackendChangeAction<TDraft extends DraftLike>(params: {
  peptideScorerBackend: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideScorerBackend, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideScorerBackend
  }));
}

export function handleRuntimePeptidePopulationSizeChangeAction<TDraft extends DraftLike>(params: {
  peptidePopulationSize: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptidePopulationSize, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const population = Math.max(2, Math.min(100, Math.floor(Number(peptidePopulationSize) || 16)));
    const currentElite = Number(options.peptideEliteSize);
    const elite =
      Number.isFinite(currentElite)
        ? Math.max(1, Math.min(population - 1, Math.floor(currentElite)))
        : Math.min(5, population - 1);
    return {
      ...options,
      peptidePopulationSize: population,
      peptideEliteSize: elite
    };
  });
}

export function handleRuntimePeptideEliteSizeChangeAction<TDraft extends DraftLike>(params: {
  peptideEliteSize: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideEliteSize, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const population = Math.max(2, Math.floor(Number(options.peptidePopulationSize) || 16));
    return {
      ...options,
      peptideEliteSize: Math.max(1, Math.min(population - 1, Math.floor(Number(peptideEliteSize) || 5)))
    };
  });
}

export function handleRuntimePeptideResiduePoolChangeAction<TDraft extends DraftLike>(params: {
  peptideResiduePool: NonNullable<NonNullable<DraftLike['inputConfig']['options']>['peptideResiduePool']>;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideResiduePool, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideResiduePool
    };
    return {
      ...nextOptions,
      ...normalizePeptideNonNaturalRange(nextOptions, peptideResiduePool)
    };
  });
}

export function handleRuntimePeptideNonNaturalRangeChangeAction<TDraft extends DraftLike>(params: {
  min: number;
  max: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { min, max, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const binderLength = Math.max(1, peptideEffectiveLength(options));
    if (countSelectedNonNaturalResidues(options.peptideResiduePool) === 0) {
      return {
        ...options,
        peptideNonNaturalMin: 0,
        peptideNonNaturalMax: 0
      };
    }
    const nextMin = Math.max(0, Math.min(binderLength, Math.floor(Number(min) || 0)));
    const nextMax = Math.max(Math.max(options.peptideOralDelivery ? 0 : 1, nextMin), Math.min(binderLength, Math.floor(Number(max) || 0)));
    return {
      ...options,
      peptideNonNaturalMin: nextMin,
      peptideNonNaturalMax: nextMax
    };
  });
}

export function handleRuntimePeptideBicyclicLinkerCcdChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicLinkerCcd: 'SEZ' | '29N' | 'ZBR';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicLinkerCcd, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideBicyclicLinkerCcd
  }));
}

export function handleRuntimePeptideBicyclicCysPositionModeChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicCysPositionMode: 'auto' | 'manual';
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicCysPositionMode, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideBicyclicCysPositionMode
  }));
}

export function handleRuntimePeptideBicyclicFixTerminalCysChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicFixTerminalCys: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicFixTerminalCys, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideBicyclicFixTerminalCys
    };
    return {
      ...nextOptions,
      ...normalizeBicyclicPositions(nextOptions)
    };
  });
}

export function handleRuntimePeptideBicyclicIncludeExtraCysChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicIncludeExtraCys: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicIncludeExtraCys, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideBicyclicIncludeExtraCys
  }));
}

export function handleRuntimePeptideSolubilityChangeAction<TDraft extends DraftLike>(params: {
  peptideSolubility: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideSolubility, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideSolubility,
    ...(peptideSolubility && options.peptideDesignMode !== 'bicyclic' ? { peptideDesignMode: 'cyclic' as const } : {})
  }));
}

export function handleRuntimePeptideOralDeliveryChangeAction<TDraft extends DraftLike>(params: {
  peptideOralDelivery: boolean;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideOralDelivery, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    if (!peptideOralDelivery) return { ...options, peptideOralDelivery };
    const next = withOralLengthWindow({
      ...options,
      peptideOralDelivery,
      ...(options.peptideDesignMode === 'bicyclic' ? {} : { peptideDesignMode: 'cyclic' as const }),
      peptideChirality: 'l' as const,
      peptideDockingMode: 'fixed' as const
    });
    return { ...next, ...normalizePeptideInitializationOptions(next) };
  });
}

export function handleRuntimePeptideBicyclicCys1PosChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicCys1Pos: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicCys1Pos, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideBicyclicCys1Pos
    };
    return {
      ...nextOptions,
      ...normalizeBicyclicPositions(nextOptions)
    };
  });
}

export function handleRuntimePeptideBicyclicCys2PosChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicCys2Pos: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicCys2Pos, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideBicyclicCys2Pos
    };
    return {
      ...nextOptions,
      ...normalizeBicyclicPositions(nextOptions)
    };
  });
}

export function handleRuntimePeptideBicyclicCys3PosChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicCys3Pos: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicCys3Pos, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const nextOptions = {
      ...options,
      peptideBicyclicCys3Pos
    };
    return {
      ...nextOptions,
      ...normalizeBicyclicPositions(nextOptions)
    };
  });
}

const BICYCLIC_LAYOUT_PARAM_KEYS = [
  'peptideBicyclicRing1',
  'peptideBicyclicRing2',
  'peptideBicyclicRatio1',
  'peptideBicyclicRatio2',
  'peptideBicyclicRatio3'
] as const;

function readBicyclicLayoutParams(options: NonNullable<DraftLike['inputConfig']['options']>): CysLayoutParams {
  const referenceLength = Math.max(
    8,
    Math.floor(Number(options.peptideBicyclicCys3Pos) || 15)
  );
  return {
    ring: {
      ring1: clampInteger(Number(options.peptideBicyclicRing1), 1, 100, 4),
      ring2: clampInteger(Number(options.peptideBicyclicRing2), 1, 100, 6)
    },
    ratio: {
      pct1: clampInteger(Number(options.peptideBicyclicRatio1), 0, 100, 15),
      pct2: clampInteger(Number(options.peptideBicyclicRatio2), 0, 100, 50),
      pct3: clampInteger(Number(options.peptideBicyclicRatio3), 0, 100, 100)
    },
    absolute: {
      cys1: clampInteger(Number(options.peptideBicyclicCys1Pos), 1, 999, 3),
      cys2: clampInteger(Number(options.peptideBicyclicCys2Pos), 1, 999, 8),
      cys3: referenceLength
    }
  };
}

export function handleRuntimePeptideBicyclicCysLayoutChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicCysLayout: CysLayoutMode;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicCysLayout, setDraft } = params;
  patchDraftOptions(setDraft, (options) => {
    const currentLayout = readBicyclicLayoutParams(options);
    const referenceLength = Math.max(
      5,
      Math.floor(Number(options.peptideLengthMax ?? options.peptideBinderLength ?? currentLayout.absolute.cys3) || 15)
    );
    const fixTerminal = options.peptideBicyclicFixTerminalCys !== false;
    const from: CysLayoutMode = readBicyclicLayoutMode(options);
    const converted = convertLayoutParams(
      from,
      peptideBicyclicCysLayout,
      currentLayout,
      referenceLength,
      fixTerminal
    );
    const next: NonNullable<DraftLike['inputConfig']['options']> = {
      ...options,
      peptideBicyclicCysLayout
    };
    if (peptideBicyclicCysLayout === 'auto') {
      for (const key of BICYCLIC_LAYOUT_PARAM_KEYS) delete next[key];
      return next;
    }
    return {
      ...next,
      ...(peptideBicyclicCysLayout === 'ring' ? { peptideBicyclicFixTerminalCys: true } : {}),
      peptideBicyclicRing1: converted.ring.ring1,
      peptideBicyclicRing2: converted.ring.ring2,
      peptideBicyclicRatio1: converted.ratio.pct1,
      peptideBicyclicRatio2: converted.ratio.pct2,
      peptideBicyclicRatio3: converted.ratio.pct3,
      peptideBicyclicCys1Pos: Math.min(converted.absolute.cys1, referenceLength),
      peptideBicyclicCys2Pos: Math.min(converted.absolute.cys2, referenceLength),
      peptideBicyclicCys3Pos: Math.min(converted.absolute.cys3, referenceLength)
    };
  });
}

function readBicyclicLayoutMode(options: NonNullable<DraftLike['inputConfig']['options']>): CysLayoutMode {
  const explicit = String(options.peptideBicyclicCysLayout || '').trim();
  if (explicit === 'ring' || explicit === 'ratio' || explicit === 'absolute' || explicit === 'auto') {
    return explicit;
  }
  return options.peptideBicyclicCysPositionMode === 'manual' ? 'absolute' : 'auto';
}

export function handleRuntimePeptideBicyclicRingChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicRing1: number;
  peptideBicyclicRing2: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicRing1, peptideBicyclicRing2, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideBicyclicRing1: clampInteger(Number(peptideBicyclicRing1), 1, 100, 4),
    peptideBicyclicRing2: clampInteger(Number(peptideBicyclicRing2), 1, 100, 6)
  }));
}

export function handleRuntimePeptideBicyclicRatioChangeAction<TDraft extends DraftLike>(params: {
  peptideBicyclicRatio1: number;
  peptideBicyclicRatio2: number;
  peptideBicyclicRatio3?: number;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { peptideBicyclicRatio1, peptideBicyclicRatio2, peptideBicyclicRatio3, setDraft } = params;
  patchDraftOptions(setDraft, (options) => ({
    ...options,
    peptideBicyclicRatio1: clampInteger(Number(peptideBicyclicRatio1), 0, 100, 15),
    peptideBicyclicRatio2: clampInteger(Number(peptideBicyclicRatio2), 0, 100, 50),
    ...(peptideBicyclicRatio3 !== undefined
      ? { peptideBicyclicRatio3: clampInteger(Number(peptideBicyclicRatio3), 0, 100, 100) }
      : {})
  }));
}

export function handleTaskNameChangeAction<TDraft extends { taskName: string }>(params: {
  value: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { value, setDraft } = params;
  setDraft((d) => (d ? { ...d, taskName: value } : d));
}

export function handleTaskSummaryChangeAction<TDraft extends { taskSummary: string }>(params: {
  value: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { value, setDraft } = params;
  setDraft((d) => (d ? { ...d, taskSummary: limitTaskSummary(value) } : d));
}

export function handleOpenTaskHistoryAction(params: {
  event: { preventDefault: () => void };
  taskHistoryPath: string;
  setRunRedirectTaskId: Dispatch<SetStateAction<string | null>>;
  navigate: (to: string) => void;
}): void {
  const { event, taskHistoryPath, setRunRedirectTaskId, navigate } = params;
  event.preventDefault();
  setRunRedirectTaskId(null);
  if (window.location.pathname === taskHistoryPath) return;
  navigate(taskHistoryPath);
}

export function handlePredictionComponentsChangeAction<TDraft extends DraftLike>(params: {
  components: InputComponent[];
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
}): void {
  const { components, setDraft } = params;
  setDraft((d) =>
    d
      ? {
          ...d,
          inputConfig: {
            ...d.inputConfig,
            version: 1,
            components
          }
        }
      : d
  );
}

export function handlePredictionProteinTemplateChangeAction(params: {
  componentId: string;
  upload: ProteinTemplateUpload | null;
  setPickedResidue: Dispatch<
    SetStateAction<{
      chainId: string;
      residue: number;
      atomName?: string;
    } | null>
  >;
  setProteinTemplates: Dispatch<SetStateAction<Record<string, ProteinTemplateUpload>>>;
}): void {
  const { componentId, upload, setPickedResidue, setProteinTemplates } = params;
  setPickedResidue(null);
  setProteinTemplates((prev) => {
    const next = { ...prev };
    if (upload) {
      next[componentId] = upload;
    } else {
      delete next[componentId];
    }
    return next;
  });
}

export function handlePredictionTemplateResiduePickAction(params: {
  pick: MolstarResiduePick;
  setPickedResidue: Dispatch<
    SetStateAction<{
      chainId: string;
      residue: number;
      atomName?: string;
    } | null>
  >;
}): void {
  const { pick, setPickedResidue } = params;
  setPickedResidue({
    chainId: pick.chainId,
    residue: pick.residue,
    atomName: pick.atomName
  });
}

export function handleLeadOptimizationLigandSmilesChangeAction<TDraft extends { inputConfig: DraftLike['inputConfig'] }>(params: {
  value: string;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
  withLeadOptimizationLigandSmiles: (
    inputConfig: TDraft['inputConfig'],
    value: string
  ) => TDraft['inputConfig'];
}): void {
  const { value, setDraft, withLeadOptimizationLigandSmiles } = params;
  setDraft((d) => {
    if (!d) return d;
    return {
      ...d,
      inputConfig: withLeadOptimizationLigandSmiles(d.inputConfig, value)
    };
  });
}
