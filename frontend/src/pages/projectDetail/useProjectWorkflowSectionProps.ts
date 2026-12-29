import type { PeptideDockingMode, Protenix2DockMode } from '../../types/models';
import type { CSSProperties, Dispatch, KeyboardEvent, PointerEvent, ReactNode, RefObject, SetStateAction } from 'react';
import type {
  AffinityDockPocket,
  AffinityScoringMode,
  CustomCcdMoleculeInput,
  InputComponent,
  PeptideFixedModification,
  PeptideResiduePoolSelection,
  ProteinTemplateUpload,
  VirtualScreeningPredictionRecord
} from '../../types/models';
import type { MolstarResiduePick } from '../../components/project/MolstarViewer';
import type { AffinitySignalCard } from '../../components/project/AffinityWorkspace';
import type { LeadOptPersistedUploads } from '../../components/project/leadopt/hooks/useLeadOptReferenceFragment';
import { buildProjectResultsSectionProps } from './workflowSectionProps';
import type { AffinityWorkflowSectionProps } from './AffinityWorkflowSection';
import type { LeadOptimizationWorkflowSectionProps } from './LeadOptimizationWorkflowSection';
import type { PredictionWorkflowSectionProps } from './PredictionWorkflowSection';
import type { VirtualScreeningLibraryChange, VirtualScreeningWorkflowSectionProps } from './VirtualScreeningWorkflowSection';
import type { WorkflowRuntimeSettingsSectionProps } from './WorkflowRuntimeSettingsSection';
import { handleLeadOptimizationLigandSmilesChangeAction } from './editorActions';
import { withLeadOptimizationLigandSmiles } from '../../utils/leadOptimization';
import type { LeadOptHaloSnapshot } from '../../components/project/LeadOptimizationWorkspace';
import type { LeadOptHaloCandidate } from '../../components/project/leadopt/hooks/useLeadOptHaloRun';
import { addDResidues, isDResidue } from '../../components/project/dockingResidues';
import { replacePocketPositions, togglePocketResidue } from './predictionPocketConstraints';
import { allowedConstraintTypesFor, engineSupportsFeature } from '../../config/engineCapabilities';
import type { PredictionOptions } from '../../types/models';
import type { ProjectWorkspaceDraft, WorkspaceTab } from './workspaceTypes';

const EMPTY_SNAPSHOT_RECORD: Record<string, unknown> = {};

interface UseProjectWorkflowSectionPropsInput {
  isPredictionWorkflow: boolean;
  isPeptideDesignWorkflow: boolean;
  isVirtualScreeningWorkflow: boolean;
  isAffinityWorkflow: boolean;
  isLeadOptimizationWorkflow: boolean;
  workflowTitle: string;
  workflowShortTitle: string;
  projectTaskState: string;
  projectTaskId: string;
  statusInfo: Record<string, unknown> | null;
  progressPercent: number;
  onPeptideRequestStructure?: (options?: { preferredStructureName?: string }) => Promise<void> | void;
  resultsGridRef: RefObject<HTMLDivElement>;
  isResultsResizing: boolean;
  resultsGridStyle: CSSProperties;
  onResultsResizerPointerDown: (event: PointerEvent<HTMLDivElement>) => void;
  onResultsResizerKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
  snapshotCards: AffinitySignalCard[];
  snapshotConfidence: Record<string, unknown> | null;
  snapshotAffinity: Record<string, unknown> | null;
  resultChainIds: string[];
  selectedResultTargetChainId: string | null;
  selectedResultLigandChainId: string | null;
  displayStructureText: string;
  displayStructureConfidenceText: string;
  displayStructureFormat: 'pdb' | 'cif';
  displayStructureColorMode: 'default' | 'alphafold';
  displayStructureName: string;
  confidenceBackend: string;
  projectBackend: string;
  predictionLigandPreview: ReactNode;
  predictionLigandRadarSmiles: string;
  hasAffinityDisplayStructure: boolean;
  affinityDisplayStructureText: string;
  affinityDisplayStructureFormat: 'pdb' | 'cif';
  affinityResultLigandSmiles: string;
  affinityResultLigandAtomPlddts: number[];
  affinityTargetChainIds: string[];
  affinityLigandChainId: string;
  snapshotLigandAtomPlddts: number[];
  snapshotPlddt: number | null;
  snapshotIptm: number | null;
  snapshotSelectedPairIptm: number | null;
  selectedResultLigandSequence: string;
  designedBinderComponent: InputComponent | null;
  selectedResultLigandComponentType: InputComponent['type'] | null;
  designedBinderChainId: string | null;
  designedBinderResiduePlddts: number[] | null;
  canEdit: boolean;
  submitting: boolean;
  affinityTargetFileName: string;
  affinityLigandFileName: string;
  affinityLigandSmiles: string;
  affinityPreviewLigandSmiles: string;
  affinityMode: AffinityScoringMode;
  affinityDockPocket: import('../../types/models').AffinityDockPocket | null;
  affinityConfidenceOnlyUiValue: boolean;
  affinityConfidenceOnlyUiLocked: boolean;
  affinityPreviewStructureText: string;
  affinityPreviewStructureFormat: 'pdb' | 'cif';
  affinityPreviewLigandOverlayText: string;
  affinityPreviewLigandOverlayFormat: 'pdb' | 'cif';
  onAffinityTargetFileChange: (file: File | null) => void;
  onAffinityLigandFileChange: (file: File | null) => void;
  onAffinityConfidenceOnlyChange: (checked: boolean) => void;
  onAffinityModeChange: (mode: AffinityScoringMode) => void;
  onAffinityDockPocketChange: (pocket: import('../../types/models').AffinityDockPocket | null) => void;
  affinityDockBlind: boolean;
  onAffinityDockBlindChange: (blind: boolean) => void;
  setAffinityLigandSmiles: (value: string) => void;
  leadOptProteinSequence: string;
  leadOptLigandSmiles: string;
  leadOptTargetChain: string;
  leadOptLigandChain: string;
  leadOptReferenceScopeKey?: string;
  leadOptPersistedReferenceUploads?: LeadOptPersistedUploads;
  onLeadOptReferenceUploadsChange?: (uploads: LeadOptPersistedUploads) => void;
  onLeadOptHaloTaskQueued: (payload: { taskId: string; requestPayload: Record<string, unknown> }) => void | Promise<void>;
  onLeadOptHaloTaskCompleted: (payload: {
    taskId: string;
    candidates: LeadOptHaloCandidate[];
    roundsLog: Array<Record<string, unknown>>;
    roundsCompleted: number | null;
    totalRounds: number | null;
    mode: string;
    backend: string;
  }) => void | Promise<void>;
  onLeadOptHaloTaskFailed: (payload: { taskId: string; error: string }) => void | Promise<void>;
  onLeadOptNavigateToResults?: () => void;
  leadOptHaloSnapshot?: LeadOptHaloSnapshot | null;
  leadOptOptions: PredictionOptions;
  onLeadOptOptionChange: (
    key: 'leadOptMode' | 'leadOptBackend' | 'leadOptRounds' | 'leadOptBudgetPerRound' | 'leadOptScaffoldHopRatio'
      | 'leadOptPocketCenter' | 'leadOptReferenceSmiles' | 'leadOptKeepFragmentSmiles' | 'leadOptEditAtomIndices',
    value: string | number | null
  ) => void;
  onLeadOptDockPocketChange?: (pocket: import('../../types/models').AffinityDockPocket | null) => void;
  onPocketEditingChange: (editing: boolean) => void;
  setDraft: Dispatch<SetStateAction<ProjectWorkspaceDraft | null>>;
  setWorkspaceTab: Dispatch<SetStateAction<WorkspaceTab>>;
  workspaceTab: WorkspaceTab;
  componentsWorkspaceRef: RefObject<HTMLDivElement>;
  isComponentsResizing: boolean;
  componentsGridStyle: CSSProperties;
  onComponentsResizerPointerDown: (event: PointerEvent<HTMLDivElement>) => void;
  onComponentsResizerKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
  components: InputComponent[];
  onComponentsChange: (components: InputComponent[]) => void;
  virtualScreeningInput: string;
  virtualScreeningInputMode: 'upload' | 'paste';
  virtualScreeningInputFileName: string;
  virtualScreeningPredictionRecords: Record<string, VirtualScreeningPredictionRecord>;
  onVirtualScreeningPredictionRecordsChange?: (
    records: Record<string, VirtualScreeningPredictionRecord>
  ) => void;
  proteinTemplates: Record<string, ProteinTemplateUpload>;
  isDockingEngineAvailable: boolean;
  protenix2DockMode: Protenix2DockMode;
  hasPocket: boolean;
  customResidueLibrary: CustomCcdMoleculeInput[];
  onCustomResidueLibraryChange: (library: CustomCcdMoleculeInput[]) => void;
  onProteinTemplateChange: (componentId: string, upload: ProteinTemplateUpload | null) => void;
  activeComponentId: string | null;
  setActiveComponentId: Dispatch<SetStateAction<string | null>>;
  onProteinTemplateResiduePick: (pick: MolstarResiduePick) => void;
  predictionConstraintsWorkspaceProps: Omit<PredictionWorkflowSectionProps, 'isVisible'>['constraintsWorkspaceProps'];
  predictionComponentsSidebarProps: Omit<PredictionWorkflowSectionProps, 'isVisible'>['componentsSidebarProps'];
  backend: string;
  seed: number | null;
  lowVram: boolean;
  peptideDesignMode: 'linear' | 'cyclic' | 'bicyclic';
  peptideChirality: 'l' | 'd';
  peptideDockingMode: PeptideDockingMode;
  peptideStructureMode: 'auto' | 'helix' | 'hairpin' | 'strand_loop';
  peptideBinderLength: number;
  peptideLengthMin: number;
  peptideLengthMax: number;
  peptideUseInitialSequence: boolean;
  peptideInitialSequence: string;
  peptideStructureUpload?: {
    fileName: string;
    format: 'pdb' | 'cif';
    content: string;
    chainId: string;
  } | null;
  onPeptideStructureUploadChange?: (upload: {
    fileName: string;
    format: 'pdb' | 'cif';
    content: string;
    chainId: string;
  } | null) => void;
  peptideSequenceMask: string;
  peptideFixedModifications?: PeptideFixedModification[];
  onPeptideFixedModificationsChange?: (next: PeptideFixedModification[]) => void;
  peptideExcludedAAs?: string[];
  onPeptideExcludedAAsChange?: (next: string[]) => void;
  peptideIterations: number;
  peptideTargetComponentId?: string | null;
  peptideTargetChainId?: string | null;
  peptideTargetSequence?: string;
  peptidePocketCenter?: string;
  peptidePocketResidues?: string;
  peptidePocketBox?: number;
  peptideDockPocket?: AffinityDockPocket | null;
  onPeptideDockPocketChange?: (pocket: AffinityDockPocket | null) => void;
  peptidePopulationSize: number;
  peptideEliteSize: number;
  peptideResiduePool: PeptideResiduePoolSelection[];
  peptideResiduePoolAvailable?: boolean;
  peptideNonNaturalMin: number;
  peptideNonNaturalMax: number;
  peptideBicyclicLinkerCcd: 'SEZ' | '29N' | 'ZBR';
  peptideBicyclicFixTerminalCys: boolean;
  peptideBicyclicIncludeExtraCys: boolean;
  peptideOralDelivery: boolean;
  peptideSolubility: boolean;
  peptideBicyclicCys1Pos: number;
  peptideBicyclicCysLayout: 'auto' | 'ring' | 'ratio' | 'absolute';
  peptideBicyclicRing1: number;
  peptideBicyclicRing2: number;
  peptideBicyclicRatio1: number;
  peptideBicyclicRatio2: number;
  peptideBicyclicRatio3: number;
  peptideBicyclicCys2Pos: number;
  peptideBicyclicCys3Pos: number;
  onBackendChange: (backend: string) => void;
  onSeedChange: (seed: number | null) => void;
  rfd4Spec: string;
  onRfd4SpecChange: (value: string) => void;
  onLowVramChange: (lowVram: boolean) => void;
  onPeptideDesignModeChange: (mode: 'linear' | 'cyclic' | 'bicyclic') => void;
  onPeptideChiralityChange: (chirality: 'l' | 'd') => void;
  onPeptideDockingModeChange: (mode: PeptideDockingMode) => void;
  onPeptideStructureModeChange: (mode: 'auto' | 'helix' | 'hairpin' | 'strand_loop') => void;
  onPeptideLengthRange: (min: number, max: number) => void;
  onPeptideUseInitialSequenceChange: (value: boolean) => void;
  onPeptideInitialSequenceChange: (value: string) => void;
  onPeptideSequenceMaskChange: (value: string) => void;
  onPeptideIterationsChange: (value: number) => void;
  peptideProposerBackend?: 'esm3' | 'rfd4';
  onPeptideProposerBackendChange?: (value: 'esm3' | 'rfd4') => void;
  peptideScorerBackend?: string;
  onPeptideScorerBackendChange?: (value: string) => void;
  onPeptidePocketFieldChange: (field: 'peptidePocketCenter' | 'peptidePocketResidues' | 'peptidePocketBox', value: string | number | null) => void;
  onPeptidePopulationSizeChange: (value: number) => void;
  onPeptideEliteSizeChange: (value: number) => void;
  onPeptideResiduePoolChange: (value: PeptideResiduePoolSelection[]) => void;
  onPeptideNonNaturalRangeChange: (min: number, max: number) => void;
  onPeptideBicyclicLinkerCcdChange: (value: 'SEZ' | '29N' | 'ZBR') => void;
  onPeptideBicyclicFixTerminalCysChange: (value: boolean) => void;
  onPeptideBicyclicIncludeExtraCysChange: (value: boolean) => void;
  onPeptideOralDeliveryChange: (value: boolean) => void;
  onPeptideSolubilityChange: (value: boolean) => void;
  onPeptideBicyclicCys1PosChange: (value: number) => void;
  onPeptideBicyclicCysLayoutChange: (value: 'auto' | 'ring' | 'ratio' | 'absolute') => void;
  onPeptideBicyclicRingChange: (ring1: number, ring2: number) => void;
  onPeptideBicyclicRatioChange: (pct1: number, pct2: number, pct3?: number) => void;
  onPeptideBicyclicCys2PosChange: (value: number) => void;
  onPeptideBicyclicCys3PosChange: (value: number) => void;
}

interface UseProjectWorkflowSectionPropsResult {
  projectResultsSectionProps: ReturnType<typeof buildProjectResultsSectionProps>;
  affinityWorkflowSectionProps: Omit<AffinityWorkflowSectionProps, 'isVisible'>;
  leadOptimizationWorkflowSectionProps: Omit<LeadOptimizationWorkflowSectionProps, 'isVisible'>;
  predictionWorkflowSectionProps: Omit<PredictionWorkflowSectionProps, 'isVisible'>;
  virtualScreeningWorkflowSectionProps: Omit<VirtualScreeningWorkflowSectionProps, 'isVisible'>;
  workflowRuntimeSettingsSectionProps: Omit<WorkflowRuntimeSettingsSectionProps, 'isVisible'>;
}

const EMPTY_PROJECT_RESULTS_SECTION_PROPS = {} as ReturnType<typeof buildProjectResultsSectionProps>;
const EMPTY_AFFINITY_WORKFLOW_SECTION_PROPS = {} as Omit<AffinityWorkflowSectionProps, 'isVisible'>;
const EMPTY_LEAD_OPTIMIZATION_WORKFLOW_SECTION_PROPS = {} as Omit<LeadOptimizationWorkflowSectionProps, 'isVisible'>;
const EMPTY_PREDICTION_WORKFLOW_SECTION_PROPS = {} as Omit<PredictionWorkflowSectionProps, 'isVisible'>;
const EMPTY_VIRTUAL_SCREENING_WORKFLOW_SECTION_PROPS = {} as Omit<VirtualScreeningWorkflowSectionProps, 'isVisible'>;
const EMPTY_WORKFLOW_RUNTIME_SETTINGS_SECTION_PROPS = {} as Omit<WorkflowRuntimeSettingsSectionProps, 'isVisible'>;

export function useProjectWorkflowSectionProps({
  isPredictionWorkflow,
  isPeptideDesignWorkflow,
  isVirtualScreeningWorkflow,
  isAffinityWorkflow,
  isLeadOptimizationWorkflow,
  workflowTitle,
  workflowShortTitle,
  projectTaskState,
  projectTaskId,
  statusInfo,
  progressPercent,
  onPeptideRequestStructure,
  resultsGridRef,
  isResultsResizing,
  resultsGridStyle,
  onResultsResizerPointerDown,
  onResultsResizerKeyDown,
  snapshotCards,
  snapshotConfidence,
  snapshotAffinity,
  resultChainIds,
  selectedResultTargetChainId,
  selectedResultLigandChainId,
  displayStructureText,
  displayStructureConfidenceText,
  displayStructureFormat,
  displayStructureColorMode,
  displayStructureName,
  confidenceBackend,
  projectBackend,
  predictionLigandPreview,
  predictionLigandRadarSmiles,
  hasAffinityDisplayStructure,
  affinityDisplayStructureText,
  affinityDisplayStructureFormat,
  affinityResultLigandSmiles,
  affinityResultLigandAtomPlddts,
  affinityTargetChainIds,
  affinityLigandChainId,
  snapshotLigandAtomPlddts,
  snapshotPlddt,
  snapshotIptm,
  snapshotSelectedPairIptm,
  selectedResultLigandSequence,
  designedBinderComponent,
  selectedResultLigandComponentType,
  designedBinderChainId,
  designedBinderResiduePlddts,
  canEdit,
  submitting,
  affinityTargetFileName,
  affinityLigandFileName,
  affinityLigandSmiles,
  affinityPreviewLigandSmiles,
  affinityMode,
  affinityDockPocket,
  affinityConfidenceOnlyUiValue,
  affinityConfidenceOnlyUiLocked,
  affinityPreviewStructureText,
  affinityPreviewStructureFormat,
  affinityPreviewLigandOverlayText,
  affinityPreviewLigandOverlayFormat,
  onAffinityTargetFileChange,
  onAffinityLigandFileChange,
  onAffinityConfidenceOnlyChange,
  onAffinityModeChange,
  onAffinityDockPocketChange,
  affinityDockBlind,
  onAffinityDockBlindChange,
  setAffinityLigandSmiles,
  leadOptProteinSequence,
  leadOptLigandSmiles,
  leadOptTargetChain,
  leadOptLigandChain,
  leadOptReferenceScopeKey,
  leadOptPersistedReferenceUploads,
  leadOptOptions,
  onLeadOptOptionChange = (() => {}) as (
    key: 'leadOptMode' | 'leadOptBackend' | 'leadOptRounds' | 'leadOptBudgetPerRound' | 'leadOptScaffoldHopRatio'
      | 'leadOptPocketCenter' | 'leadOptReferenceSmiles' | 'leadOptKeepFragmentSmiles' | 'leadOptEditAtomIndices',
    value: string | number | null
  ) => void,
  onLeadOptDockPocketChange = (() => {}) as (pocket: import('../../types/models').AffinityDockPocket | null) => void,
  onLeadOptReferenceUploadsChange,
  onLeadOptHaloTaskQueued,
  onLeadOptHaloTaskCompleted,
  onLeadOptHaloTaskFailed,
  onLeadOptNavigateToResults,
  leadOptHaloSnapshot = null,
  setDraft,
  onPocketEditingChange,
  setWorkspaceTab,
  workspaceTab,
  componentsWorkspaceRef,
  isComponentsResizing,
  componentsGridStyle,
  onComponentsResizerPointerDown,
  onComponentsResizerKeyDown,
  components,
  onComponentsChange,
  virtualScreeningInput,
  virtualScreeningInputMode,
  virtualScreeningInputFileName,
  virtualScreeningPredictionRecords,
  onVirtualScreeningPredictionRecordsChange,
  proteinTemplates,
  protenix2DockMode,
  hasPocket,
  isDockingEngineAvailable,
  customResidueLibrary,
  onCustomResidueLibraryChange,
  onProteinTemplateChange,
  activeComponentId,
  setActiveComponentId,
  onProteinTemplateResiduePick,
  predictionConstraintsWorkspaceProps,
  predictionComponentsSidebarProps,
  backend,
  seed,
  lowVram,
  onBackendChange,
  onSeedChange,
  rfd4Spec,
  onRfd4SpecChange,
  onLowVramChange,
  peptideDesignMode,
  peptideChirality,
  peptideDockingMode,
  peptideStructureMode,
  peptideBinderLength,
  peptideLengthMin,
  peptideLengthMax,
  peptideUseInitialSequence,
  peptideInitialSequence,
  peptideStructureUpload = null,
  onPeptideStructureUploadChange = () => {},
  peptideSequenceMask,
  peptideFixedModifications,
  onPeptideFixedModificationsChange = () => {},
  peptideExcludedAAs = [],
  onPeptideExcludedAAsChange = () => {},
  peptideIterations,
  peptideTargetComponentId,
  peptideTargetChainId,
  peptideTargetSequence,
  peptidePocketCenter,
  peptidePocketResidues,
  peptidePocketBox,
  peptideDockPocket,
  onPeptideDockPocketChange,
  peptidePopulationSize,
  peptideEliteSize,
  peptideResiduePool,
  peptideResiduePoolAvailable = true,
  peptideNonNaturalMin,
  peptideNonNaturalMax,
  peptideBicyclicLinkerCcd,
  peptideBicyclicFixTerminalCys,
  peptideBicyclicIncludeExtraCys,
  peptideOralDelivery,
  peptideSolubility,
  peptideBicyclicCys1Pos,
  peptideBicyclicCysLayout,
  peptideBicyclicRing1,
  peptideBicyclicRing2,
  peptideBicyclicRatio1,
  peptideBicyclicRatio2,
  peptideBicyclicRatio3,
  peptideBicyclicCys2Pos,
  peptideBicyclicCys3Pos,
  onPeptideDesignModeChange,
  onPeptideChiralityChange,
  onPeptideDockingModeChange,
  onPeptideStructureModeChange,
  onPeptideLengthRange,
  onPeptideUseInitialSequenceChange,
  onPeptideInitialSequenceChange,
  onPeptideSequenceMaskChange,
  onPeptideIterationsChange,
  peptideProposerBackend,
  onPeptideProposerBackendChange,
  peptideScorerBackend,
  onPeptideScorerBackendChange,
  onPeptidePocketFieldChange,
  onPeptidePopulationSizeChange,
  onPeptideEliteSizeChange,
  onPeptideResiduePoolChange,
  onPeptideNonNaturalRangeChange,
  onPeptideBicyclicLinkerCcdChange,
  onPeptideBicyclicFixTerminalCysChange,
  onPeptideBicyclicIncludeExtraCysChange,
  onPeptideOralDeliveryChange,
  onPeptideSolubilityChange,
  onPeptideBicyclicCys1PosChange,
  onPeptideBicyclicCysLayoutChange,
  onPeptideBicyclicRingChange,
  onPeptideBicyclicRatioChange,
  onPeptideBicyclicCys2PosChange,
  onPeptideBicyclicCys3PosChange
}: UseProjectWorkflowSectionPropsInput): UseProjectWorkflowSectionPropsResult {
  void snapshotIptm;
  void snapshotLigandAtomPlddts;
  const onLeadOptimizationLigandSmilesChange = (value: string) => {
    handleLeadOptimizationLigandSmilesChangeAction({
      value,
      setDraft,
      withLeadOptimizationLigandSmiles
    });
  };
  const affinityEffectiveLigandSmiles = affinityLigandSmiles.trim() || affinityPreviewLigandSmiles.trim();
  const shouldBuildProjectResultsSection = workspaceTab === 'results' && !isLeadOptimizationWorkflow;
  const shouldBuildAffinityWorkflowSection = isAffinityWorkflow && workspaceTab === 'components';
  const shouldBuildLeadOptimizationWorkflowSection =
    isLeadOptimizationWorkflow && (workspaceTab === 'components' || workspaceTab === 'results');
  const shouldBuildPredictionWorkflowSection =
    isPredictionWorkflow && !isVirtualScreeningWorkflow &&
    (workspaceTab === 'components' || workspaceTab === 'constraints');
  const shouldBuildVirtualScreeningWorkflowSection =
    isVirtualScreeningWorkflow && workspaceTab === 'components';
  const shouldBuildWorkflowRuntimeSettingsSection =
    workspaceTab === 'components' && !isLeadOptimizationWorkflow && !isVirtualScreeningWorkflow;
  const normalizedBackend = String(backend || '').trim().toLowerCase();
  const isNessoBackend = normalizedBackend === 'nesso' || normalizedBackend === 'nesso1' || normalizedBackend === 'nesso-1';
  const takesFeature = (backend: string, feature: 'msa' | 'cyclic' | 'template') =>
    !backend || engineSupportsFeature(backend, feature, 'prediction');
  const projectResultsSectionProps = shouldBuildProjectResultsSection
    ? buildProjectResultsSectionProps({
        isPredictionWorkflow,
        isPeptideDesignWorkflow,
        isVirtualScreeningWorkflow,
        isAffinityWorkflow,
        workflowTitle,
        workflowShortTitle,
        projectTaskState,
        projectTaskId,
        resultsGridRef,
        isResultsResizing,
        resultsGridStyle,
        onResizerPointerDown: onResultsResizerPointerDown,
        onResizerKeyDown: onResultsResizerKeyDown,
        snapshotCards,
        snapshotConfidence: snapshotConfidence || EMPTY_SNAPSHOT_RECORD,
        snapshotAffinity: snapshotAffinity || EMPTY_SNAPSHOT_RECORD,
        resultChainIds,
        selectedResultTargetChainId,
        selectedResultLigandChainId,
        displayStructureText,
        displayStructureConfidenceText,
        displayStructureFormat,
        displayStructureColorMode,
        displayStructureName,
        confidenceBackend,
        projectBackend,
        predictionLigandPreview,
        predictionLigandRadarSmiles,
        hasAffinityDisplayStructure,
        affinityDisplayStructureText,
        affinityDisplayStructureFormat,
        affinityLigandSmiles: affinityResultLigandSmiles,
        affinityPrimaryTargetChainId: affinityTargetChainIds[0] || null,
        affinityLigandAtomPlddts: affinityResultLigandAtomPlddts,
        affinityLigandConfidenceHint: snapshotPlddt,
        selectedResultLigandSequence,
        designedBinderComponent,
        selectedLigandComponentType: selectedResultLigandComponentType,
        designedBinderChainId,
        designedBinderResiduePlddts,
        peptideFallbackPlddt: snapshotPlddt,
        peptideFallbackIptm: snapshotSelectedPairIptm,
        statusInfo,
        progressPercent,
        isStructurePredictionAllowed: canEdit,
        virtualScreeningComponents: components,
        predictionRecords: virtualScreeningPredictionRecords,
        onPredictionRecordsChange: canEdit
          ? onVirtualScreeningPredictionRecordsChange
          : undefined,
        requestStructureAction: onPeptideRequestStructure
      })
    : EMPTY_PROJECT_RESULTS_SECTION_PROPS;
  const affinityWorkflowSectionProps = shouldBuildAffinityWorkflowSection
    ? {
        isEditable: canEdit,
        isSubmitting: submitting,
        backend,
        targetFileName: affinityTargetFileName,
        ligandFileName: affinityLigandFileName,
        ligandSmiles: affinityEffectiveLigandSmiles,
        ligandEditorInput: affinityEffectiveLigandSmiles,
        mode: affinityMode,
        dockPocket: affinityDockPocket,
        isDockBlind: affinityDockBlind,
        seed: seed ?? null,
        isConfidenceOnly: affinityConfidenceOnlyUiValue,
        isConfidenceOnlyLocked: affinityConfidenceOnlyUiLocked,
        previewTargetStructureText: affinityPreviewStructureText,
        previewTargetStructureFormat: affinityPreviewStructureFormat,
        previewLigandStructureText: affinityPreviewLigandOverlayText,
        previewLigandStructureFormat: affinityPreviewLigandOverlayFormat,
        previewLigandChainId: affinityLigandChainId,
        resultsGridRef,
        isResultsResizing,
        resultsGridStyle,
        onTargetFileChange: onAffinityTargetFileChange,
        onLigandFileChange: onAffinityLigandFileChange,
        onConfidenceOnlyChange: onAffinityConfidenceOnlyChange,
        onBackendChange,
        onModeChange: onAffinityModeChange,
        onDockPocketChange: onAffinityDockPocketChange,
        onDockBlindChange: onAffinityDockBlindChange,
        onSeedChange,
        rfd4Spec,
        onRfd4SpecChange,
        onLigandSmilesChange: setAffinityLigandSmiles,
        onResizerPointerDown: onResultsResizerPointerDown,
        onResizerKeyDown: onResultsResizerKeyDown
      }
    : EMPTY_AFFINITY_WORKFLOW_SECTION_PROPS;
  const leadOptimizationWorkflowSectionProps = shouldBuildLeadOptimizationWorkflowSection
    ? {
        workspaceTab,
        canEdit,
        submitting,
        onNavigateToResults: onLeadOptNavigateToResults || (() => setWorkspaceTab('results')),
        proteinSequence: leadOptProteinSequence,
        ligandSmiles: leadOptLigandSmiles,
        targetChain: leadOptTargetChain,
        ligandChain: leadOptLigandChain,
        onLigandSmilesChange: onLeadOptimizationLigandSmilesChange,
        referenceScopeKey: leadOptReferenceScopeKey,
        persistedReferenceUploads: leadOptPersistedReferenceUploads,
        onReferenceUploadsChange: onLeadOptReferenceUploadsChange,
        onHaloTaskQueued: onLeadOptHaloTaskQueued,
        onHaloTaskCompleted: onLeadOptHaloTaskCompleted,
        onHaloTaskFailed: onLeadOptHaloTaskFailed,
        haloSnapshot: leadOptHaloSnapshot,
        options: leadOptOptions,
        onOptionChange: onLeadOptOptionChange,
        onDockPocketChange: onLeadOptDockPocketChange
      }
    : EMPTY_LEAD_OPTIMIZATION_WORKFLOW_SECTION_PROPS;
  const { selectedWorkspaceTarget: target, selectedWorkspaceLigand: ligand } = predictionComponentsSidebarProps;
  const freeProteins = components.filter(c => c.type === 'protein' && !proteinTemplates[c.id]?.content?.trim());
  const binderId = freeProteins.length === 1 ? freeProteins[0].id : ligand?.componentId;
  const predictionPocket = shouldBuildPredictionWorkflowSection && workspaceTab === 'components' &&
    !isPeptideDesignWorkflow && target?.componentId && target.chainId &&
    allowedConstraintTypesFor(normalizedBackend, 'prediction').includes('pocket') &&
    !(normalizedBackend === 'protenix2dock' && protenix2DockMode === 'score')
    ? {
        componentId: target.componentId,
        target: target.chainId,
        binder: ligand?.chainId ?? null,
        constraints: predictionComponentsSidebarProps.constraints,
        onEditingChange: onPocketEditingChange,
        onSelectionChange: (selection: number | number[], box?: AffinityDockPocket) => {
          const chain = target.chainId;
          const binder = ligand?.chainId;
          if (!canEdit || !chain || !binder || binder === chain) return;
          setDraft((previous) => {
            if (!previous) return previous;
            const { inputConfig } = previous;
            const constraints = Array.isArray(selection)
              ? replacePocketPositions(inputConfig.constraints, chain, binder, selection, box)
              : togglePocketResidue(inputConfig.constraints, chain, binder, selection);
            return { ...previous, inputConfig: { ...inputConfig, constraints } };
          });
        }
      }
    : null;
  const predictionWorkflowSectionProps = shouldBuildPredictionWorkflowSection
    ? {
        workspaceTab,
        canEdit,
        componentsWorkspaceRef,
        isComponentsResizing,
        componentsGridStyle,
        onComponentsResizerPointerDown,
        onComponentsResizerKeyDown,
        components,
        onComponentsChange,
        proteinTemplates,
        isProteinMsaAllowed: !isNessoBackend && takesFeature(normalizedBackend, 'msa'),
        isProteinCyclicAllowed: takesFeature(normalizedBackend, 'cyclic'),
        isProteinTemplatesAllowed: takesFeature(normalizedBackend, 'template'),
        customResidueLibrary,
        onCustomResidueLibraryChange,
        onProteinTemplateChange,
        activeComponentId,
        onActiveComponentIdChange: (id: string | null) => setActiveComponentId(id),
        onProteinTemplateResiduePick,
        docking: !isPeptideDesignWorkflow && normalizedBackend === 'protenix2dock' && binderId && protenix2DockMode !== 'score'
          ? { componentId: binderId, mode: protenix2DockMode } : null,
        predictionPocket,
        peptideTargetPocket:
          isPeptideDesignWorkflow && peptideTargetComponentId
            ? {
                componentId: peptideTargetComponentId,
                chainId: peptideTargetChainId ?? null,
                sequence: peptideTargetSequence ?? '',
                pocketCenter: peptidePocketCenter ?? '',
                pocketResidues: peptidePocketResidues ?? '',
                pocketBox: peptidePocketBox ?? 6,
                dockPocket: peptideDockPocket ?? null,
                onPocketFieldChange: onPeptidePocketFieldChange,
                onDockPocketChange:
                  onPeptideDockPocketChange ||
                  (() => {
                  })
              }
            : null,
        constraintsWorkspaceProps: predictionConstraintsWorkspaceProps,
        componentsSidebarProps: predictionComponentsSidebarProps
      }
    : EMPTY_PREDICTION_WORKFLOW_SECTION_PROPS;
  const virtualScreeningWorkflowSectionProps = shouldBuildVirtualScreeningWorkflowSection
    ? {
        canEdit,
        componentsWorkspaceRef,
        isComponentsResizing,
        componentsGridStyle,
        onComponentsResizerPointerDown,
        onComponentsResizerKeyDown,
        components,
        onComponentsChange,
        activeComponentId,
        onActiveComponentIdChange: (id: string | null) => setActiveComponentId(id),
        screeningInput: virtualScreeningInput,
        screeningInputMode: virtualScreeningInputMode,
        screeningInputFileName: virtualScreeningInputFileName,
        onScreeningLibraryChange: ({ value, mode, fileName }: VirtualScreeningLibraryChange) => {
          setDraft((previous) => {
            if (!previous) return previous;
            return {
              ...previous,
              inputConfig: {
                ...previous.inputConfig,
                options: {
                  ...previous.inputConfig.options,
                  virtualScreeningInput: value,
                  virtualScreeningInputMode: mode,
                  virtualScreeningInputFileName: fileName
                }
              }
            };
          });
        }
      }
    : EMPTY_VIRTUAL_SCREENING_WORKFLOW_SECTION_PROPS;
  const workflowRuntimeSettingsSectionProps = shouldBuildWorkflowRuntimeSettingsSection
    ? {
        isEditable: canEdit,
        isPredictionWorkflow,
        isPeptideDesignWorkflow,
        isDockingEngineAvailable,
        protenix2DockMode,
        hasPocket,
        chainCount: components.length,
        templateCount: components.filter((component) => proteinTemplates[component.id]?.content?.trim()).length,
        onProtenix2DockModeChange: (mode: Protenix2DockMode) => {
          setDraft((previous) => {
            if (!previous) return previous;
            const { inputConfig } = previous;
            const options = { ...inputConfig.options, protenix2DockMode: mode };
            const nextComponents = inputConfig.components.map(component =>
              mode === 'fixed' && component.id === binderId && component.modifications?.some(isDResidue)
                ? { ...component, modifications: addDResidues(component.sequence, component.modifications) }
                : component
            );
            return { ...previous, inputConfig: { ...inputConfig, options, components: nextComponents } };
          });
        },
        isAffinityWorkflow,
        backend,
        seed: seed ?? null,
        rfd4Spec,
        onRfd4SpecChange,
        isLowVram: lowVram,
        peptideDesignMode,
        peptideChirality,
        peptideDockingMode,
        peptideStructureMode,
        peptideBinderLength,
        peptideLengthMin,
        peptideLengthMax,
        isPeptideUseInitialSequence: peptideUseInitialSequence,
        peptideInitialSequence,
        peptideStructureUpload,
        onPeptideStructureUploadChange,
        peptideSequenceMask,
        peptideFixedModifications,
        onPeptideFixedModificationsChange,
        peptideExcludedAAs,
        onPeptideExcludedAAsChange,
        peptideIterations,
        peptidePopulationSize,
        peptideEliteSize,
        peptideResiduePool,
        hasPeptideResiduePool: peptideResiduePoolAvailable,
        peptideNonNaturalMin,
        peptideNonNaturalMax,
        peptideCustomResidueLibrary: customResidueLibrary,
        onCustomResidueLibraryChange,
        peptideBicyclicLinkerCcd,
        isPeptideBicyclicFixTerminalCys: peptideBicyclicFixTerminalCys,
        isPeptideBicyclicIncludeExtraCys: peptideBicyclicIncludeExtraCys,
        isPeptideOralDelivery: peptideOralDelivery,
        isPeptideSolubility: peptideSolubility,
        peptideBicyclicCys1Pos,
        peptideBicyclicCysLayout,
        peptideBicyclicRing1,
        peptideBicyclicRing2,
        peptideBicyclicRatio1,
        peptideBicyclicRatio2,
        peptideBicyclicRatio3,
        peptideBicyclicCys2Pos,
        peptideBicyclicCys3Pos,
        onBackendChange,
        onSeedChange,
        onLowVramChange,
        onPeptideDesignModeChange,
        onPeptideChiralityChange,
        onPeptideDockingModeChange,
        onPeptideStructureModeChange,
        onPeptideLengthRange,
        onPeptideUseInitialSequenceChange,
        onPeptideInitialSequenceChange,
        onPeptideSequenceMaskChange,
        onPeptideIterationsChange,
        peptideProposerBackend,
        onPeptideProposerBackendChange,
        peptideScorerBackend,
        onPeptideScorerBackendChange,
        onPeptidePopulationSizeChange,
        onPeptideEliteSizeChange,
        onPeptideResiduePoolChange,
        onPeptideNonNaturalRangeChange,
        onPeptideBicyclicLinkerCcdChange,
        onPeptideBicyclicFixTerminalCysChange,
        onPeptideBicyclicIncludeExtraCysChange,
        onPeptideOralDeliveryChange,
        onPeptideSolubilityChange,
        onPeptideBicyclicCys1PosChange,
        onPeptideBicyclicCysLayoutChange,
        onPeptideBicyclicRingChange,
        onPeptideBicyclicRatioChange,
        onPeptideBicyclicCys2PosChange,
        onPeptideBicyclicCys3PosChange
      }
    : EMPTY_WORKFLOW_RUNTIME_SETTINGS_SECTION_PROPS;

  return {
    projectResultsSectionProps,
    affinityWorkflowSectionProps,
    leadOptimizationWorkflowSectionProps,
    predictionWorkflowSectionProps,
    virtualScreeningWorkflowSectionProps,
    workflowRuntimeSettingsSectionProps
  };
}
