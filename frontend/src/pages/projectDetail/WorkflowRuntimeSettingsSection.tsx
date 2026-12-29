import type { Protenix2DockMode } from '../../types/models';
import { PeptideDockingField, PredictionDockingField } from './PeptideDockingField';
import type { PeptideDockingMode } from '../../types/models';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { CustomResidueEditorModal } from './CustomResidueEditorModal';
import { CommitNumberInput } from '../../components/common/CommitNumberInput';
import { MemoLigand2DPreview } from '../../components/project/Ligand2DPreview';
import { buildCustomResidueCatalog, BUILT_IN_PROTEIN_MODIFICATIONS, NATURAL_AMINO_ACID_RESIDUES, type ResidueCatalogEntry } from '../../components/project/residueCatalog';
import { AMINO_ACID_BACKBONE_SMARTS } from '../../utils/inputValidation';
import {
  detectCustomResidueBackbone,
  molHasAminoAcidBackbone,
  validateBackboneSlots,
  validateCustomResidueBackbone
} from '../../utils/rdkitClient';
import type { CustomCcdMoleculeInput, CustomResidueBackbone, PeptideFixedModification, PeptideResiduePoolSelection } from '../../types/models';
import { normalizePredictionBackend } from './projectDraftUtils';
import {
  DOCKING_ENGINE_ID,
  DOCKING_ENGINE_REQUIRES_TEMPLATE,
  replacementEngine
} from '../../utils/dockingEngine';
import { backendLabel, engineOptionsFor, engineShapesDesignObjectives, peptideEngineOptionsFor, engineSupportsChirality, engineSupportsDesignMode, engineSupportsPeptideRole, type DesignMode } from '../../config/engineCapabilities';
import { firstBackboneSlotError, generateCustomResidueCode, type BackboneSlotErrors } from '../../utils/constraintAtomOptions';
import { useAuth } from '../../hooks/useAuth';
import { InfoTip } from '../../components/common/InfoTip';
import { MetricHelp } from '../../components/project/peptideDesignResults/MetricHelp';
import { ORAL_DELIVERY_BICYCLIC_MIN_LENGTH, ORAL_DELIVERY_MAX_LENGTH, ORAL_DELIVERY_MIN_LENGTH, ORAL_DELIVERY_RESIDUES } from '../../utils/peptideOralDelivery';
import { CUSTOM_RESIDUE_SCAFFOLD_SMILES } from './peptideCustomResidues';
import { PeptideCysSpectrum } from '../../components/project/PeptideCysSpectrum';
import { Field } from '../../components/common/Field';
import { FileUploadInput } from '../../components/common/FileUploadInput';
import {
  resolveAnchorsAtLength,
  validateCysLayout,
  cysLayoutRangeNotice,
  type CysLayoutMode,
  type CysLayoutParams
} from '../../utils/peptideCysLayout';

type CysSlot = 'cys1' | 'cys2' | 'cys3';
type BicyclicLinkerType = 'SEZ' | '29N' | 'ZBR';

const BICYCLIC_LINKERS: Array<{ type: BicyclicLinkerType; name: string; smiles: string }> = [
  { type: 'ZBR', name: 'TBMB (tris-bromomethylbenzene)', smiles: 'Brc1c(CBr)cc(CBr)cc1CBr' },
  { type: 'SEZ', name: '1,3,5-Trimethylbenzene core', smiles: 'Cc1cc(C)cc(C)c1' },
  { type: '29N', name: 'Triazinane linker', smiles: 'CC(=O)CCN1CN(CC(=O)CC)CN(CC(=O)CC)C1' }
];


type ResiduePlacementRule = 'any' | 'n_term' | 'c_term' | 'terminal';

function customDefinition(entry?: ResidueCatalogEntry): CustomCcdMoleculeInput | undefined {
  if (!entry?.smiles) return;
  const { ccd, smiles, baseResidue, label, backbone, cTerminalAmidated } = entry;
  return { ccd, smiles, baseResidue, label, backbone, cTerminalAmidated };
}

function residuePlacementRule(entry: ResidueCatalogEntry): ResiduePlacementRule {
  return entry.placement || 'any';
}

function normalizePoolEntryKind(entry: ResidueCatalogEntry): PeptideResiduePoolSelection['kind'] {
  return entry.group === 'Natural' ? 'natural' : entry.custom ? 'custom' : 'preset';
}

function placementLabel(rule: ResiduePlacementRule): string {
  if (rule === 'n_term') return 'N-terminal only';
  if (rule === 'c_term') return 'C-terminal only';
  if (rule === 'terminal') return 'Terminal positions only';
  return 'Any editable position';
}

function normalizeCustomResidueCode(value: string): string {
  return value.replace(/[^A-Za-z0-9_-]/g, '').toUpperCase().slice(0, 12);
}

const PEPTIDE_EFFORT_PRESETS = [
  { id: 'quick', label: 'Quick', iterations: 6, populationSize: 8, eliteSize: 3 },
  { id: 'balanced', label: 'Standard', iterations: 12, populationSize: 16, eliteSize: 5 },
  { id: 'thorough', label: 'Extended', iterations: 24, populationSize: 32, eliteSize: 8 }
] as const;

const CUSTOM_BACKBONE_SLOTS = ['n', 'ca', 'c', 'o', 'oxt'] as const;
const CUSTOM_BACKBONE_SLOT_LABELS: Record<(typeof CUSTOM_BACKBONE_SLOTS)[number], string> = {
  n: 'N',
  ca: 'CA',
  c: 'C',
  o: 'O',
  oxt: 'OXT'
};


const PEPTIDE_AA_LETTERS = 'ACDEFGHIKLMNPQRSTVWY'.split('');

export interface WorkflowRuntimeSettingsSectionProps {
  isVisible: boolean;
  isEditable: boolean;
  isPredictionWorkflow: boolean;
  isPeptideDesignWorkflow: boolean;
  isDockingEngineAvailable: boolean;
  protenix2DockMode?: Protenix2DockMode;
  onProtenix2DockModeChange?: (mode: Protenix2DockMode) => void;
  chainCount?: number;
  templateCount?: number;
  hasPocket?: boolean;
  isAffinityWorkflow: boolean;
  backend: string;
  seed: number | null;
  isLowVram: boolean;
  peptideDesignMode: 'linear' | 'cyclic' | 'bicyclic';
  peptideChirality: 'l' | 'd';
  peptideDockingMode: PeptideDockingMode;
  peptideStructureMode: 'auto' | 'helix' | 'hairpin' | 'strand_loop';
  peptideBinderLength: number;
  peptideLengthMin: number;
  peptideLengthMax: number;
  isPeptideUseInitialSequence: boolean;
  peptideInitialSequence: string;
  peptideStructureUpload: {
    fileName: string; format: 'pdb' | 'cif'; content: string; chainId: string;
  } | null;
  onPeptideStructureUploadChange: (upload: {
    fileName: string; format: 'pdb' | 'cif'; content: string; chainId: string;
  } | null) => void;
  peptideSequenceMask: string;
  peptideFixedModifications?: PeptideFixedModification[];
  onPeptideFixedModificationsChange: (next: PeptideFixedModification[]) => void;
  peptideExcludedAAs: string[];
  onPeptideExcludedAAsChange: (next: string[]) => void;
  peptideIterations: number;
  peptidePopulationSize: number;
  peptideEliteSize: number;
  peptideResiduePool: PeptideResiduePoolSelection[];
  hasPeptideResiduePool?: boolean;
  peptideNonNaturalMin: number;
  peptideNonNaturalMax: number;
  peptideCustomResidueLibrary: CustomCcdMoleculeInput[];
  onCustomResidueLibraryChange: (library: CustomCcdMoleculeInput[]) => void;
  peptideBicyclicLinkerCcd: BicyclicLinkerType;
  peptideBicyclicCysLayout: CysLayoutMode;
  peptideBicyclicRing1: number;
  peptideBicyclicRing2: number;
  peptideBicyclicRatio1: number;
  peptideBicyclicRatio2: number;
  peptideBicyclicRatio3: number;
  isPeptideBicyclicFixTerminalCys: boolean;
  isPeptideBicyclicIncludeExtraCys: boolean;
  isPeptideOralDelivery: boolean;
  isPeptideSolubility: boolean;
  peptideBicyclicCys1Pos: number;
  peptideBicyclicCys2Pos: number;
  peptideBicyclicCys3Pos: number;
  onBackendChange: (backend: string) => void;
  onSeedChange: (seed: number | null) => void;
  rfd4Spec: string;
  onRfd4SpecChange: (value: string) => void;
  onLowVramChange: (isLowVram: boolean) => void;
  onPeptideDesignModeChange: (mode: 'linear' | 'cyclic' | 'bicyclic') => void;
  onPeptideChiralityChange: (chirality: 'l' | 'd') => void;
  onPeptideDockingModeChange: (mode: PeptideDockingMode) => void;
  onPeptideStructureModeChange: (
    mode: 'auto' | 'helix' | 'hairpin' | 'strand_loop'
  ) => void;
  onPeptideLengthRange: (min: number, max: number) => void;
  onPeptideUseInitialSequenceChange: (value: boolean) => void;
  onPeptideInitialSequenceChange: (value: string) => void;
  onPeptideSequenceMaskChange: (value: string) => void;
  onPeptideIterationsChange: (value: number) => void;
  peptideProposerBackend?: 'esm3' | 'rfd4';
  onPeptideProposerBackendChange?: (value: 'esm3' | 'rfd4') => void;
  peptideScorerBackend?: string;
  onPeptideScorerBackendChange?: (value: string) => void;
  onPeptidePopulationSizeChange: (value: number) => void;
  onPeptideEliteSizeChange: (value: number) => void;
  onPeptideResiduePoolChange: (value: PeptideResiduePoolSelection[]) => void;
  onPeptideNonNaturalRangeChange: (min: number, max: number) => void;
  onPeptideBicyclicLinkerCcdChange: (value: BicyclicLinkerType) => void;
  onPeptideBicyclicCysLayoutChange: (value: CysLayoutMode) => void;
  onPeptideBicyclicRingChange: (ring1: number, ring2: number) => void;
  onPeptideBicyclicRatioChange: (pct1: number, pct2: number, pct3?: number) => void;
  onPeptideBicyclicFixTerminalCysChange: (value: boolean) => void;
  onPeptideBicyclicIncludeExtraCysChange: (value: boolean) => void;
  onPeptideOralDeliveryChange: (value: boolean) => void;
  onPeptideSolubilityChange: (value: boolean) => void;
  onPeptideBicyclicCys1PosChange: (value: number) => void;
  onPeptideBicyclicCys2PosChange: (value: number) => void;
  onPeptideBicyclicCys3PosChange: (value: number) => void;
}

export function WorkflowRuntimeSettingsSection({
  isVisible,
  isEditable,
  isPredictionWorkflow,
  protenix2DockMode = 'fixed',
  onProtenix2DockModeChange,
  chainCount = 0,
  templateCount = 0,
  hasPocket = false,
  isPeptideDesignWorkflow,
  isDockingEngineAvailable = true,
  isAffinityWorkflow,
  backend,
  seed,
  isLowVram,
  peptideDesignMode,
  peptideChirality,
  peptideDockingMode,
  peptideStructureMode,
  peptideBinderLength,
  peptideLengthMin,
  peptideLengthMax,
  isPeptideUseInitialSequence,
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
  hasPeptideResiduePool = true,
  peptideNonNaturalMin,
  peptideNonNaturalMax,
  peptideCustomResidueLibrary,
  onCustomResidueLibraryChange,
  peptideBicyclicLinkerCcd,
  peptideBicyclicCysLayout,
  peptideBicyclicRing1,
  peptideBicyclicRing2,
  peptideBicyclicRatio1,
  peptideBicyclicRatio2,
  peptideBicyclicRatio3,
  isPeptideBicyclicFixTerminalCys,
  isPeptideBicyclicIncludeExtraCys,
  isPeptideOralDelivery,
  isPeptideSolubility,
  peptideBicyclicCys1Pos,
  peptideBicyclicCys2Pos,
  peptideBicyclicCys3Pos,
  onBackendChange,
  onSeedChange,
  rfd4Spec,
  onRfd4SpecChange,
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
  peptideProposerBackend = 'esm3',
  onPeptideProposerBackendChange,
  peptideScorerBackend = 'protenix2dock',
  onPeptideScorerBackendChange,
  onPeptidePopulationSizeChange,
  onPeptideEliteSizeChange,
  onPeptideResiduePoolChange,
  onPeptideNonNaturalRangeChange,
  onPeptideBicyclicLinkerCcdChange,
  onPeptideBicyclicCysLayoutChange,
  onPeptideBicyclicRingChange,
  onPeptideBicyclicRatioChange,
  onPeptideBicyclicFixTerminalCysChange,
  onPeptideBicyclicIncludeExtraCysChange,
  onPeptideOralDeliveryChange,
  onPeptideSolubilityChange,
  onPeptideBicyclicCys1PosChange,
  onPeptideBicyclicCys2PosChange,
  onPeptideBicyclicCys3PosChange
}: WorkflowRuntimeSettingsSectionProps) {
  const { session } = useAuth();
  const currentUserId = session?.userId ?? null;
  const [activeCysSlot, setActiveCysSlot] = useState<CysSlot>('cys1');
  const [structureUploadError, setStructureUploadError] = useState<string | null>(null);
  const [customFixedPosition, setCustomFixedPosition] = useState<number | null>(null);
  const [customEditorOpen, setCustomEditorOpen] = useState(false);
  const [customEditingCcd, setCustomEditingCcd] = useState('');
  const [customDraftName, setCustomDraftName] = useState('Custom residue');
  const [customDraftBaseResidue, setCustomDraftBaseResidue] = useState('A');
  const [customDraftSmiles, setCustomDraftSmiles] = useState(CUSTOM_RESIDUE_SCAFFOLD_SMILES);
  const [customDraftValid, setCustomDraftValid] = useState(false);
  const [customDraftBackbone, setCustomDraftBackbone] = useState<Partial<CustomResidueBackbone>>({});
  const [customDraftAmidated, setCustomDraftAmidated] = useState(false);
  const [customDraftAutoStatus, setCustomDraftAutoStatus] = useState<'idle' | 'failed'>('idle');
  const [customDraftSlotErrors, setCustomDraftSlotErrors] = useState<BackboneSlotErrors>({});
  const [armedBackboneSlot, setArmedBackboneSlot] = useState<(typeof CUSTOM_BACKBONE_SLOTS)[number] | null>(null);
  const skipBackboneAutoDetectRef = useRef(false);
  const prevCustomDraftAmidatedRef = useRef(customDraftAmidated);
  const manualOverrideBackboneRef = useRef(false);
  const customDraftBackboneRef = useRef(customDraftBackbone);
  customDraftBackboneRef.current = customDraftBackbone;
  const normalizedBackend = isAffinityWorkflow ? 'boltz' : normalizePredictionBackend(backend);
  const hasPropertyObjective = isPeptideOralDelivery || isPeptideSolubility;
  const isRfd4Strategy = isPeptideDesignWorkflow && peptideProposerBackend === 'rfd4';
  const showReceptor = normalizedBackend === DOCKING_ENGINE_ID && !isRfd4Strategy;
  const showPredictionMode = isPredictionWorkflow && !isPeptideDesignWorkflow && showReceptor;
  const dChiralityAvailable =
    engineSupportsChirality(peptideProposerBackend, 'd') &&
    engineSupportsChirality(isRfd4Strategy ? peptideScorerBackend : normalizedBackend, 'd');
  const peptideBackendAllowed = isRfd4Strategy || engineSupportsPeptideRole(normalizedBackend, 'score');
  useEffect(() => {
    if (isPeptideDesignWorkflow && !peptideBackendAllowed) {
      onBackendChange('protenix2dock');
    }
  }, [isPeptideDesignWorkflow, peptideBackendAllowed, onBackendChange]);
  const [backendMirror, setBackendMirror] = useState<string>(normalizedBackend);
  const [residuePoolOpen, setResiduePoolOpen] = useState(false);
  useEffect(() => {
    setBackendMirror(normalizedBackend);
  }, [normalizedBackend]);
  const displayedBackend = isPeptideDesignWorkflow ? backendMirror : normalizedBackend;

  const handlePeptideBackendSelect = (value: string) => {
    setBackendMirror(value);
    onBackendChange(value);
  };
  const canEditRuntimeIdentity = isEditable || isPredictionWorkflow || isPeptideDesignWorkflow || isAffinityWorkflow;
  const isBicyclicMode = isPeptideDesignWorkflow && peptideDesignMode === 'bicyclic';
  useEffect(() => {
    const supportsMode = engineSupportsDesignMode(normalizedBackend, peptideDesignMode as DesignMode);
    if (
      isPeptideDesignWorkflow &&
      peptideDesignMode !== 'linear' &&
      !supportsMode &&
      canEditRuntimeIdentity
    ) {
      onBackendChange('protenix2dock');
    }
  }, [isPeptideDesignWorkflow, peptideDesignMode, peptideChirality, normalizedBackend, canEditRuntimeIdentity, onBackendChange]);
  useEffect(() => {
    const selected = isRfd4Strategy ? peptideScorerBackend : normalizedBackend;
    if (selected === DOCKING_ENGINE_ID && !isDockingEngineAvailable && canEditRuntimeIdentity) {
      const replacement = replacementEngine(peptideEngineOptionsFor({
        role: 'score',
        chirality: (peptideChirality as 'l' | 'd') || 'l',
        designMode: (peptideDesignMode as 'linear' | 'cyclic' | 'bicyclic') || 'linear',
      }));
      if (replacement) {
        if (isRfd4Strategy) {
          onPeptideScorerBackendChange?.(replacement);
        } else {
          setBackendMirror(replacement);
          onBackendChange(replacement);
        }
      }
    }
  }, [
    isDockingEngineAvailable, isRfd4Strategy, peptideScorerBackend, normalizedBackend, peptideChirality,
    peptideDesignMode, canEditRuntimeIdentity, onBackendChange, onPeptideScorerBackendChange
  ]);
  const cysReferenceLength = Math.max(8, peptideLengthMax || peptideBinderLength || 20);
  const lengthLocked = peptideLengthMin === peptideLengthMax;
  const effectiveDesignLength = lengthLocked
    ? peptideLengthMin
    : (peptideLengthMax || peptideBinderLength || 20);
  const cysPositionAuto = peptideBicyclicCysLayout === 'auto';
  const cysLayoutParams: CysLayoutParams = useMemo(
    () => ({
      ring: { ring1: peptideBicyclicRing1, ring2: peptideBicyclicRing2 },
      ratio: { pct1: peptideBicyclicRatio1, pct2: peptideBicyclicRatio2, pct3: peptideBicyclicRatio3 },
      absolute: {
        cys1: peptideBicyclicCys1Pos,
        cys2: peptideBicyclicCys2Pos,
        cys3: isPeptideBicyclicFixTerminalCys ? cysReferenceLength : peptideBicyclicCys3Pos
      }
    }),
    [
      peptideBicyclicRing1,
      peptideBicyclicRing2,
      peptideBicyclicRatio1,
      peptideBicyclicRatio2,
      peptideBicyclicRatio3,
      peptideBicyclicCys1Pos,
      peptideBicyclicCys2Pos,
      peptideBicyclicCys3Pos,
      isPeptideBicyclicFixTerminalCys,
      cysReferenceLength
    ]
  );
  const resolvedCysAnchors = useMemo(
    () => resolveAnchorsAtLength(peptideBicyclicCysLayout, cysLayoutParams, cysReferenceLength, isPeptideBicyclicFixTerminalCys),
    [peptideBicyclicCysLayout, cysLayoutParams, cysReferenceLength, isPeptideBicyclicFixTerminalCys]
  );
  const cysLayoutError = useMemo(
    () => (isBicyclicMode ? validateCysLayout({
      mode: peptideBicyclicCysLayout,
      layout: cysLayoutParams,
      lengthMin: peptideLengthMin,
      lengthMax: peptideLengthMax,
      fixTerminalCys: isPeptideBicyclicFixTerminalCys
    }) : null),
    [isBicyclicMode, peptideBicyclicCysLayout, cysLayoutParams, peptideLengthMin, peptideLengthMax, isPeptideBicyclicFixTerminalCys]
  );
  const cysLayoutNotice = useMemo(
    () => (isBicyclicMode && !cysLayoutError ? cysLayoutRangeNotice({
      mode: peptideBicyclicCysLayout,
      layout: cysLayoutParams,
      lengthMin: peptideLengthMin,
      lengthMax: peptideLengthMax,
      fixTerminalCys: isPeptideBicyclicFixTerminalCys
    }) : null),
    [isBicyclicMode, cysLayoutError, peptideBicyclicCysLayout, cysLayoutParams, peptideLengthMin, peptideLengthMax, isPeptideBicyclicFixTerminalCys]
  );
  const cysSlotValueMap = useMemo(
    () => ({
      cys1: resolvedCysAnchors?.[0] ?? peptideBicyclicCys1Pos,
      cys2: resolvedCysAnchors?.[1] ?? peptideBicyclicCys2Pos,
      cys3: resolvedCysAnchors?.[2]
        ?? (isPeptideBicyclicFixTerminalCys ? cysReferenceLength : peptideBicyclicCys3Pos)
    }),
    [resolvedCysAnchors, peptideBicyclicCys1Pos, peptideBicyclicCys2Pos, peptideBicyclicCys3Pos, isPeptideBicyclicFixTerminalCys, cysReferenceLength]
  );
  const cysSlotMaxMap = useMemo(
    () => ({
      cys1: Math.max(1, cysReferenceLength - 2),
      cys2: isPeptideBicyclicFixTerminalCys
        ? Math.max(1, cysReferenceLength - 2)
        : Math.max(1, cysReferenceLength - 1),
      cys3: cysReferenceLength
    }),
    [cysReferenceLength, isPeptideBicyclicFixTerminalCys]
  );
  const positions = useMemo(
    () => Array.from({ length: Math.max(1, cysReferenceLength) }, (_, idx) => idx + 1),
    [cysReferenceLength]
  );
  const spectrumResolver = useMemo(
    () => (length: number) => resolveAnchorsAtLength(
      peptideBicyclicCysLayout, cysLayoutParams, length, isPeptideBicyclicFixTerminalCys),
    [peptideBicyclicCysLayout, cysLayoutParams, isPeptideBicyclicFixTerminalCys]
  );
  const rangeIsOpen = peptideLengthMin !== peptideLengthMax;
  const normalizedInitialSequence = useMemo(
    () =>
      String(peptideInitialSequence || '')
        .replace(/[\s_-]/g, '')
        .toUpperCase()
        .slice(0, effectiveDesignLength),
    [peptideInitialSequence, effectiveDesignLength]
  );
  const normalizedSequenceMask = useMemo(() => {
    const normalized = String(peptideSequenceMask || '')
      .replace(/[\s_-]/g, '')
      .toUpperCase()
      .replace(/[^ARNDCQEGHILKMFPSTWYVX]/g, '')
      .slice(0, effectiveDesignLength);
    if (!normalized) return 'X'.repeat(Math.max(1, effectiveDesignLength));
    return normalized.padEnd(Math.max(1, effectiveDesignLength), 'X');
  }, [peptideSequenceMask, effectiveDesignLength]);
  const maskChars = useMemo(() => normalizedSequenceMask.split(''), [normalizedSequenceMask]);

  useEffect(() => {
    let cancelled = false;
    setCustomDraftValid(false);
    if (!customEditorOpen) return;
    const amidatedChanged = prevCustomDraftAmidatedRef.current !== customDraftAmidated;
    prevCustomDraftAmidatedRef.current = customDraftAmidated;
    const timer = window.setTimeout(() => {
      const validate = async () => {
        const smiles = customDraftSmiles.trim();
        if (!smiles) {
          setCustomDraftValid(false);
          setCustomDraftBackbone({});
          return;
        }
        try {
          const valid = await molHasAminoAcidBackbone(smiles, true);
          if (cancelled) return;
          setCustomDraftValid(valid);
          const latestBackbone = customDraftBackboneRef.current;
          if (amidatedChanged) {
            skipBackboneAutoDetectRef.current = false;
            const anchors = manualOverrideBackboneRef.current ? latestBackbone : {};
            setCustomDraftBackbone((await detectCustomResidueBackbone(smiles, anchors, customDraftAmidated)) ?? {});
            if (cancelled) return;
            setCustomDraftAutoStatus('idle');
          } else if (manualOverrideBackboneRef.current) {
            const kept = await validateBackboneSlots(smiles, latestBackbone, customDraftAmidated);
            if (cancelled) return;
            if (CUSTOM_BACKBONE_SLOTS.some((slot) => kept[slot] !== latestBackbone[slot])) {
              setCustomDraftBackbone(kept);
            }
          } else if (skipBackboneAutoDetectRef.current) {
            skipBackboneAutoDetectRef.current = false;
          } else if (valid) {
            setCustomDraftBackbone((await detectCustomResidueBackbone(smiles, {}, customDraftAmidated)) ?? {});
            if (cancelled) return;
            setCustomDraftAutoStatus('idle');
          } else {
            setCustomDraftBackbone({});
            setCustomDraftAutoStatus('idle');
          }
        } catch {
          if (!cancelled) {
            setCustomDraftValid(false);
            setCustomDraftBackbone({});
          }
        }
      };
      void validate();
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customEditorOpen, customDraftSmiles, customDraftAmidated]);

  useEffect(() => {
    let cancelled = false;
    const recompute = async () => {
      const backboneComplete = CUSTOM_BACKBONE_SLOTS.every((slot) => customDraftBackbone[slot] !== undefined);
      if (!backboneComplete) {
        if (!cancelled) setCustomDraftSlotErrors({});
        return;
      }
      try {
        const errors = await validateCustomResidueBackbone(customDraftSmiles.trim(), customDraftBackbone as CustomResidueBackbone, customDraftAmidated);
        if (cancelled) return;
        if (!cancelled) setCustomDraftSlotErrors(errors);
      } catch {
      }
    };
    const timer = window.setTimeout(() => { void recompute(); }, 150);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customDraftBackbone, customDraftSmiles, customDraftAmidated]);

  const openCustomResidueEditor = (entry?: CustomCcdMoleculeInput, position: number | null = null) => {
    setCustomFixedPosition(position);
    const ccd = normalizeCustomResidueCode(entry?.ccd || '');
    setCustomEditingCcd(ccd);
    setCustomDraftName(entry?.label || 'Custom residue');
    setCustomDraftBaseResidue(String(entry?.baseResidue || 'A').trim().toUpperCase().slice(0, 1) || 'A');
    setCustomDraftSmiles(entry?.smiles || CUSTOM_RESIDUE_SCAFFOLD_SMILES);
    setCustomDraftAmidated(Boolean(entry?.cTerminalAmidated));
    const storedBackbone = entry?.backbone ?? null;
    if (storedBackbone) {
      setCustomDraftBackbone(storedBackbone);
      skipBackboneAutoDetectRef.current = true;
    } else {
      setCustomDraftBackbone({});
    }
    setArmedBackboneSlot(null);
    manualOverrideBackboneRef.current = Boolean(storedBackbone);
    setCustomEditorOpen(true);
  };

  const closeCustomResidueEditor = () => {
    setCustomEditorOpen(false);
    setCustomFixedPosition(null);
    setCustomEditingCcd('');
    setCustomDraftBackbone({});
    setCustomDraftAmidated(false);
    setArmedBackboneSlot(null);
  };

  const handleBackboneAtomClick = (atomIndex: number) => {
    if (!armedBackboneSlot) return;
    manualOverrideBackboneRef.current = true;
    const next: Partial<CustomResidueBackbone> = { ...customDraftBackbone };
    if (next[armedBackboneSlot] === atomIndex) {
      delete next[armedBackboneSlot];
    } else {
      for (const slot of CUSTOM_BACKBONE_SLOTS) {
        if (next[slot] === atomIndex) delete next[slot];
      }
      next[armedBackboneSlot] = atomIndex;
    }
    setCustomDraftBackbone(next);
    setCustomDraftAutoStatus('idle');
    const nextUnset = CUSTOM_BACKBONE_SLOTS.find((slot) => next[slot] === undefined);
    setArmedBackboneSlot(nextUnset ?? null);
  };

  const resetBackboneToAuto = async () => {
    manualOverrideBackboneRef.current = false;
    const detected = await detectCustomResidueBackbone(customDraftSmiles.trim(), customDraftBackbone, customDraftAmidated);
    if (detected) {
      setCustomDraftBackbone(detected);
      setCustomDraftAutoStatus('idle');
    } else {
      setCustomDraftAutoStatus('failed');
    }
    setArmedBackboneSlot(null);
  };

  const assignedBackboneIndices = CUSTOM_BACKBONE_SLOTS
    .map((slot) => customDraftBackbone[slot])
    .filter((idx): idx is number => idx !== undefined);
  const slotLabel = (slot: (typeof CUSTOM_BACKBONE_SLOTS)[number]) =>
    slot === 'oxt' && customDraftAmidated ? 'NXT' : CUSTOM_BACKBONE_SLOT_LABELS[slot];

  const backboneAtomLabels: string[] | null = assignedBackboneIndices.length
    ? (() => {
        const maxIdx = Math.max(...assignedBackboneIndices);
        const labels: string[] = new Array(maxIdx + 1).fill('');
        for (const slot of CUSTOM_BACKBONE_SLOTS) {
          const idx = customDraftBackbone[slot];
          if (idx !== undefined) labels[idx] = slotLabel(slot);
        }
        return labels;
      })()
    : null;
  const errorBackboneIndices = (CUSTOM_BACKBONE_SLOTS as readonly (keyof CustomResidueBackbone)[])
    .filter((slot) => Boolean(customDraftSlotErrors[slot]))
    .map((slot) => customDraftBackbone[slot])
    .filter((idx): idx is number => typeof idx === 'number');
  const backboneHighlightColorOverride: Record<number, [number, number, number]> | null = errorBackboneIndices.length
    ? Object.fromEntries(errorBackboneIndices.map((idx) => [idx, [0.86, 0.18, 0.18]] as [number, [number, number, number]]))
    : null;

  const customResidues = useMemo<ResidueCatalogEntry[]>(() => {
    const poolSources = (peptideResiduePool || [])
      .filter((item) => item.kind === 'custom' && String(item.smiles || '').trim())
      .map((item) => ({
        ccd: item.code,
        smiles: String(item.smiles),
        baseResidue: item.baseResidue,
        label: item.label,
        backbone: item.backbone,
        cTerminalAmidated: item.cTerminalAmidated
      }));
    const fixed = (peptideFixedModifications || []).flatMap((mod) => mod.custom ? [mod.custom] : []);
    return buildCustomResidueCatalog([...poolSources, ...fixed, ...peptideCustomResidueLibrary]);
  }, [peptideResiduePool, peptideFixedModifications, peptideCustomResidueLibrary]);

  const poolEntryFromCatalog = (
    entry: ResidueCatalogEntry,
    kind: PeptideResiduePoolSelection['kind']
  ): PeptideResiduePoolSelection => {
    if (kind === 'custom' && entry.smiles) {
      return {
        code: entry.ccd,
        kind: 'custom',
        smiles: entry.smiles,
        baseResidue: entry.baseResidue,
        label: entry.label,
        backbone: entry.backbone,
        cTerminalAmidated: entry.cTerminalAmidated
      };
    }
    return { code: entry.ccd, kind };
  };

  const onPeptideResiduePoolChangeRef = useRef(onPeptideResiduePoolChange);
  onPeptideResiduePoolChangeRef.current = onPeptideResiduePoolChange;
  useEffect(() => {
    if (!isPeptideDesignWorkflow) return;
    const libraryByCode = new Map<string, CustomCcdMoleculeInput>();
    for (const item of peptideCustomResidueLibrary) {
      const code = normalizeCustomResidueCode(item.ccd);
      if (code && String(item.smiles || '').trim()) libraryByCode.set(code, item);
    }
    if (libraryByCode.size === 0) return;
    let changed = false;
    const nextPool = peptideResiduePool.map((entry) => {
      if (entry.kind !== 'custom' || String(entry.smiles || '').trim()) return entry;
      const lib = libraryByCode.get(normalizeCustomResidueCode(entry.code));
      if (!lib) return entry;
      changed = true;
      return { ...entry, smiles: lib.smiles, baseResidue: lib.baseResidue, label: lib.label, backbone: lib.backbone, cTerminalAmidated: lib.cTerminalAmidated };
    });
    if (changed) onPeptideResiduePoolChangeRef.current(nextPool);
  }, [isPeptideDesignWorkflow, peptideResiduePool, peptideCustomResidueLibrary]);

  const residueCatalogSections = useMemo(
    () => [
      { key: 'natural', title: 'Natural amino acids', kind: 'natural' as const, entries: NATURAL_AMINO_ACID_RESIDUES },
      { key: 'preset', title: 'Preset non-natural residues', kind: 'preset' as const, entries: BUILT_IN_PROTEIN_MODIFICATIONS },
      { key: 'custom', title: 'Custom library', kind: 'custom' as const, entries: customResidues }
    ],
    [customResidues]
  );
  const residueCatalog = useMemo(
    () => residueCatalogSections.flatMap((section) => section.entries),
    [residueCatalogSections]
  );
  const selectedResidueKeySet = useMemo(() => {
    const selected = new Set<string>();
    if (Array.isArray(peptideResiduePool)) {
      peptideResiduePool.forEach((item) => selected.add(`${item.kind}:${item.code}`));
    }
    if (hasPeptideResiduePool && selected.size === 0) {
      NATURAL_AMINO_ACID_RESIDUES.forEach((item) => selected.add(`natural:${item.ccd}`));
    }
    return selected;
  }, [peptideResiduePool, hasPeptideResiduePool]);
  const selectedNonNaturalCount = useMemo(
    () =>
      residueCatalogSections
        .filter((section) => section.kind !== 'natural')
        .flatMap((section) => section.entries.map((entry) => `${section.kind}:${entry.ccd}`))
        .filter((key) => selectedResidueKeySet.has(key)).length,
    [residueCatalogSections, selectedResidueKeySet]
  );
  const selectedNaturalCount = useMemo(
    () => NATURAL_AMINO_ACID_RESIDUES.filter((entry) => selectedResidueKeySet.has(`natural:${entry.ccd}`)).length,
    [selectedResidueKeySet]
  );
  const residuePoolControlsDisabled = !isEditable;
  const fixedModificationsDisabled = !isEditable;
  const fixedPositionLimit = peptideLengthMin || effectiveDesignLength;
  const fixedPositions = new Set(peptideFixedModifications?.map((mod) => mod.position));
  const reservedAnchors = new Set<number>();
  if (isBicyclicMode) {
    for (let length = fixedPositionLimit; length <= effectiveDesignLength; length += 1) {
      const anchors = resolveAnchorsAtLength(peptideBicyclicCysLayout, cysLayoutParams, length, isPeptideBicyclicFixTerminalCys);
      anchors?.forEach((position) => reservedAnchors.add(position));
    }
  }
  const availablePosition = Array.from({ length: fixedPositionLimit }, (_, i) => i + 1)
    .find((position) => !fixedPositions.has(position) && !reservedAnchors.has(position));
  const fixedResidueChoices = [
    ...(isPeptideOralDelivery ? [] : NATURAL_AMINO_ACID_RESIDUES),
    ...BUILT_IN_PROTEIN_MODIFICATIONS,
    ...customResidues
  ].filter((entry) => !isPeptideOralDelivery || (residuePlacementRule(entry) === 'any' && !entry.cTerminalAmidated));
  const protectedResiduePositions = useMemo(() => {
    const protectedSet = new Set<number>();
    maskChars.forEach((maskChar, idx) => {
      if (maskChar && maskChar !== 'X') protectedSet.add(idx + 1);
    });
    if (isBicyclicMode) {
      Object.values(cysSlotValueMap).forEach((pos) => {
        const normalized = Math.max(1, Math.min(effectiveDesignLength, Math.floor(Number(pos) || 1)));
        protectedSet.add(normalized);
      });
    }
    return protectedSet;
  }, [maskChars, isBicyclicMode, cysSlotValueMap, effectiveDesignLength]);
  const residuePlacementStatusByKey = useMemo(() => {
    const status = new Map<string, { selectable: boolean; allowedPositions: number[]; reason: string; placement: string }>();
    residueCatalogSections.forEach((section) => {
      section.entries.forEach((entry) => {
        const key = `${section.kind}:${entry.ccd}`;
        const rule = residuePlacementRule(entry);
        if (isPeptideOralDelivery && (rule !== 'any' || entry.cTerminalAmidated)) {
          status.set(key, { selectable: false, allowedPositions: [], reason: 'Terminal-only residues are unavailable in permeability mode.', placement: placementLabel(rule) });
          return;
        }
        let candidatePositions = positions;
        if (rule === 'n_term') candidatePositions = positions.filter((position) => position === 1);
        if (rule === 'c_term') candidatePositions = positions.filter((position) => position === effectiveDesignLength);
        if (rule === 'terminal') candidatePositions = positions.filter((position) => position === 1 || position === effectiveDesignLength);
        if (isBicyclicMode && section.kind === 'natural' && entry.ccd === 'CYS') {
          status.set(key, {
            selectable: false,
            allowedPositions: [],
            reason: 'Cys positions are controlled by bicyclic linker settings in this mode.',
            placement: 'Bicyclic linker controlled'
          });
          return;
        }
        const allowedPositions = candidatePositions.filter((position) => !protectedResiduePositions.has(position));
        const placement = entry.placementLabel || placementLabel(rule);
        let reason = allowedPositions.length > 0 ? `${placement}; ${allowedPositions.length} editable position${allowedPositions.length === 1 ? '' : 's'} available.` : '';
        if (allowedPositions.length === 0) {
          reason = `${placement}; no editable position is available with the current mask and design mode.`;
          if (rule === 'n_term' && protectedResiduePositions.has(1)) reason = `${placement}; position 1 is fixed by the sequence mask.`;
          if (rule === 'c_term' && protectedResiduePositions.has(effectiveDesignLength)) reason = `${placement}; the C-terminal position is fixed by the sequence mask.`;
          if (rule === 'terminal') reason = `${placement}; both terminal positions are fixed or protected.`;
        }
        status.set(key, {
          selectable: allowedPositions.length > 0,
          allowedPositions,
          reason,
          placement
        });
      });
    });
    return status;
  }, [residueCatalogSections, positions, effectiveDesignLength, protectedResiduePositions, isBicyclicMode, isPeptideOralDelivery]);
  const clampNonNaturalLimit = (value: number) => Math.max(0, Math.min(effectiveDesignLength, Math.floor(Number(value) || 0)));
  const toggleResiduePoolEntry = (entry: ResidueCatalogEntry) => {
    if (residuePoolControlsDisabled) return;
    const kind = normalizePoolEntryKind(entry);
    const key = `${kind}:${entry.ccd}`;
    const next = new Set(selectedResidueKeySet);
    if (next.has(key)) {
      next.delete(key);
    } else if (residuePlacementStatusByKey.get(key)?.selectable !== false) {
      next.add(key);
    } else {
      return;
    }
    const ordered = residueCatalog
      .map((item) => poolEntryFromCatalog(item, normalizePoolEntryKind(item)))
      .filter((item) => next.has(`${item.kind}:${item.code}`));
    onPeptideResiduePoolChange(ordered);
  };

  const setResidueSectionSelection = (sectionKind: PeptideResiduePoolSelection['kind'], entries: ResidueCatalogEntry[], selected: boolean) => {
    if (residuePoolControlsDisabled) return;
    const next = new Set(selectedResidueKeySet);
    entries.forEach((entry) => {
      const key = `${sectionKind}:${entry.ccd}`;
      if (selected) {
        if (residuePlacementStatusByKey.get(key)?.selectable !== false) next.add(key);
      } else {
        next.delete(key);
      }
    });
    const ordered = residueCatalogSections
      .flatMap((section) =>
        section.entries.map((entry) => poolEntryFromCatalog(entry, section.kind))
      )
      .filter((item) => next.has(`${item.kind}:${item.code}`));
    onPeptideResiduePoolChange(ordered);
  };


  const allowsAmidation = (position: number) =>
    peptideDesignMode === 'linear' && lengthLocked && position === effectiveDesignLength;
  const fixedResidueError = customFixedPosition !== null && customDraftAmidated && !allowsAmidation(customFixedPosition)
    ? 'Amidation requires the last position of a fixed-length linear peptide.'
    : undefined;

  const setFixedResidue = (position: number, ccd: string, custom?: CustomCcdMoleculeInput) => {
    const next = [...(peptideFixedModifications || [])];
    const index = next.findIndex((mod) => mod.position === position);
    next[index < 0 ? next.length : index] = { position, ccd, ...(custom && { custom }) };
    onPeptideFixedModificationsChange(next);
  };

  const saveCustomResidueDraft = () => {
    if (fixedResidueError || residuePoolControlsDisabled || !customDraftValid || firstBackboneSlotError(customDraftSlotErrors)) return;
    const smiles = customDraftSmiles.trim();
    if (!smiles) return;
    const ccd = customEditingCcd || normalizeCustomResidueCode(generateCustomResidueCode(currentUserId, smiles));
    if (!ccd) return;
    const baseResidue = customDraftBaseResidue.trim().toUpperCase().slice(0, 1) || undefined;
    const label = customDraftName.trim() || 'Custom residue';
    const backbone: CustomResidueBackbone | undefined = CUSTOM_BACKBONE_SLOTS.every(
      (slot) => customDraftBackbone[slot] !== undefined
    )
      ? (customDraftBackbone as CustomResidueBackbone)
      : undefined;
    const nextEntry: CustomCcdMoleculeInput = { ccd, smiles, baseResidue, label, backbone, cTerminalAmidated: customDraftAmidated || undefined };
    const nextLibrary = [
      nextEntry,
      ...peptideCustomResidueLibrary.filter((item) => {
        const itemCcd = normalizeCustomResidueCode(item.ccd);
        return itemCcd !== ccd && itemCcd !== customEditingCcd;
      })
    ].slice(0, 80);
    if (customFixedPosition !== null) {
      const existing = customResidues.find((entry) => entry.ccd === ccd);
      if (existing?.smiles) {
        setFixedResidue(customFixedPosition, ccd, customDefinition(existing));
      } else {
        onCustomResidueLibraryChange(nextLibrary);
        setFixedResidue(customFixedPosition, ccd, nextEntry);
      }
      closeCustomResidueEditor();
      return;
    }
    onCustomResidueLibraryChange(nextLibrary);
    if (peptideFixedModifications?.some((mod) => mod.ccd === ccd)) {
      onPeptideFixedModificationsChange(peptideFixedModifications.map((mod) =>
        mod.ccd === ccd ? { ...mod, custom: nextEntry } : mod
      ));
      if (customEditingCcd && !selectedResidueKeySet.has(`custom:${ccd}`)) {
        closeCustomResidueEditor();
        return;
      }
    }
    const selectedKeys = new Set(selectedResidueKeySet);
    selectedKeys.add(`custom:${ccd}`);
    const freshEntry: PeptideResiduePoolSelection = { code: ccd, kind: 'custom', smiles, baseResidue, label, backbone, cTerminalAmidated: customDraftAmidated || undefined };
    const ordered = residueCatalogSections
      .flatMap((section) =>
        section.entries.map((entry) => {
          if (section.kind !== 'custom') return { code: entry.ccd, kind: section.kind };
          return normalizeCustomResidueCode(entry.ccd) === ccd ? freshEntry : poolEntryFromCatalog(entry, 'custom');
        })
      )
      .filter((item) => selectedKeys.has(`${item.kind}:${item.code}`));
    if (!ordered.some((item) => item.kind === 'custom' && normalizeCustomResidueCode(item.code) === ccd)) {
      ordered.push(freshEntry);
    }
    onPeptideResiduePoolChange(ordered);
    closeCustomResidueEditor();
  };

  const deleteCustomResidue = (ccdRaw: string) => {
    if (residuePoolControlsDisabled) return;
    const ccd = normalizeCustomResidueCode(ccdRaw);
    onCustomResidueLibraryChange(peptideCustomResidueLibrary.filter((item) => normalizeCustomResidueCode(item.ccd) !== ccd));
    onPeptideResiduePoolChange(peptideResiduePool.filter((item) => !(item.kind === 'custom' && item.code === ccd)));
    if (customEditingCcd === ccd) closeCustomResidueEditor();
  };

  const assignCysPosition = (slot: CysSlot, position: number) => {
    if (!isEditable || cysPositionAuto) return;
    if (slot === 'cys1') {
      onPeptideBicyclicCys1PosChange(position);
      return;
    }
    if (slot === 'cys2') {
      onPeptideBicyclicCys2PosChange(position);
      return;
    }
    if (isPeptideBicyclicFixTerminalCys) return;
    onPeptideBicyclicCys3PosChange(position);
  };

  const toggleMaskPosition = (position: number) => {
    if (!isEditable) return;
    const index = position - 1;
    if (index < 0 || index >= maskChars.length) return;
    const sequenceChar = normalizedInitialSequence[index] || '';
    if (!sequenceChar || sequenceChar === 'X') return;
    const nextMask = [...maskChars];
    nextMask[index] = nextMask[index] === 'X' ? sequenceChar : 'X';
    onPeptideSequenceMaskChange(nextMask.join(''));
  };

  const stretchVisual = useMemo(() => {
    const min = peptideLengthMin;
    const max = peptideLengthMax;
    if (!min || !max || min === max) return null;
    const mask = normalizedSequenceMask;
    let prefixLen = 0;
    while (prefixLen < mask.length && mask[prefixLen] !== 'X') prefixLen += 1;
    let suffixLen = 0;
    while (suffixLen < mask.length - prefixLen && mask[mask.length - 1 - suffixLen] !== 'X') suffixLen += 1;
    const middle = mask.slice(prefixLen, mask.length - suffixLen);
    if (/[^X]/.test(middle)) return null;
    const freeTotal = mask.length - prefixLen - suffixLen;
    const freeMin = min - prefixLen - suffixLen;
    if (freeMin < 1 || freeMin >= freeTotal) return null;
    return { prefixLen, suffixLen, freeTotal, freeMin, freeMax: freeTotal,
             fixedNote: `${mask.slice(0, prefixLen)}…${mask.slice(mask.length - suffixLen)}` };
  }, [normalizedSequenceMask, peptideLengthMin, peptideLengthMax]);

  const maskZones = useMemo(() => {
    const mask = normalizedSequenceMask;
    if (!mask || mask.length < 8) return null;
    let prefixLen = 0;
    while (prefixLen < mask.length && mask[prefixLen] !== 'X') prefixLen += 1;
    let suffixLen = 0;
    while (suffixLen < mask.length - prefixLen && mask[mask.length - 1 - suffixLen] !== 'X') suffixLen += 1;
    const middle = mask.slice(prefixLen, mask.length - suffixLen);
    if (prefixLen + suffixLen === 0) return null;
    const middleFixed = /[^X]/.test(middle);
    const locked = peptideLengthMin === peptideLengthMax || middleFixed;
    const freeMax = (middle.match(/X/g) || []).length;
    const freeMin = locked
      ? freeMax
      : Math.min(freeMax, Math.max(1, peptideLengthMin - prefixLen - suffixLen));
    return {
      prefixLen, suffixLen, freeMin, freeMax, middleFixed, locked,
      prefix: mask.slice(0, prefixLen), suffix: mask.slice(mask.length - suffixLen),
    };
  }, [normalizedSequenceMask, peptideLengthMin, peptideLengthMax]);

  const toggleExcludedAa = (letter: string) => {
    if (!isEditable) return;
    onPeptideExcludedAAsChange(
      peptideExcludedAAs.includes(letter)
        ? peptideExcludedAAs.filter((item) => item !== letter)
        : [...peptideExcludedAAs, letter]
    );
  };

  if (!isVisible) return null;

  return (
    <section className="panel subtle component-runtime-settings">
      <div className={showPredictionMode ? 'component-runtime-settings-row with-docking' : 'component-runtime-settings-row'}>

          <Field
            label={isPeptideDesignWorkflow
              ? <>Predict & Score <span className="required-mark">*</span></>
              : <>Backend <span className="required-mark">*</span></>}
            hint={isPeptideDesignWorkflow
              ? (isRfd4Strategy
                ? "Each RFD4 candidate runs as a separate co-folding task."
                : "Protenix supports L-peptides, Protenix2Dock supports L and D. Mol-1 and AlphaFold3 require linear L-peptides.")
              : "Predicts the structure of the selected components."}
          >
            <select
              required
              value={isRfd4Strategy ? peptideScorerBackend : displayedBackend}
              onChange={(e) => {
                if (!isPeptideDesignWorkflow) {
                  onBackendChange(e.target.value);
                } else if (isRfd4Strategy) {
                  onPeptideScorerBackendChange?.(e.target.value);
                } else {
                  handlePeptideBackendSelect(e.target.value);
                }
              }}
              disabled={!canEditRuntimeIdentity}
            >
              {(isPeptideDesignWorkflow
                ? peptideEngineOptionsFor({
                    role: 'score',
                    chirality: (peptideChirality as 'l' | 'd') || 'l',
                    designMode: (peptideDesignMode as 'linear' | 'cyclic' | 'bicyclic') || 'linear',
                  })
                : engineOptionsFor({
                    workflow: 'prediction',
                  })
              ).map((option: { value: string; label: string }) => {
                const needsTemplate = option.value === DOCKING_ENGINE_ID && !isDockingEngineAvailable;
                return (
                  <option
                    key={option.value}
                    value={option.value}
                    disabled={needsTemplate}
                    title={needsTemplate ? DOCKING_ENGINE_REQUIRES_TEMPLATE : undefined}
                  >
                    {option.label}{needsTemplate ? ' — needs receptor template' : ''}
                  </option>
                );
              })}
            </select>
            {!isDockingEngineAvailable && (isRfd4Strategy ? peptideScorerBackend : displayedBackend) === DOCKING_ENGINE_ID && (
              <span className="field-error">{DOCKING_ENGINE_REQUIRES_TEMPLATE}</span>
            )}
          </Field>

        {showPredictionMode && (
          <PredictionDockingField
            value={protenix2DockMode}
            onChange={onProtenix2DockModeChange}
            chainCount={chainCount}
            templateCount={templateCount}
            hasPocket={hasPocket}
            disabled={!canEditRuntimeIdentity}
          />
        )}
        {isPeptideDesignWorkflow && peptideEngineOptionsFor({
          role: 'design',
          chirality: (peptideChirality as 'l' | 'd') || 'l',
          designMode: (peptideDesignMode as 'linear' | 'cyclic' | 'bicyclic') || 'linear',
        }).length > 0 && (
          <Field
            label="Design Strategy"
            hint="ESM3 refines L- or D-peptides over generations. RFD4 generates L-peptides in one pass from an uploaded target structure; bicyclic design starts from a seed motif and pocket."
          >
            <select
              value={peptideProposerBackend}
              onChange={(e) => {
                const next = e.target.value === 'rfd4' ? 'rfd4' : 'esm3';
                onBackendChange(next === 'rfd4' ? 'rfd4' : peptideScorerBackend);
                onPeptideProposerBackendChange?.(next);
              }}
              disabled={!canEditRuntimeIdentity}
            >
              {peptideEngineOptionsFor({
                role: 'design',
                chirality: (peptideChirality as 'l' | 'd') || 'l',
                designMode: (peptideDesignMode as 'linear' | 'cyclic' | 'bicyclic') || 'linear',
              }).map((option: { value: string; label: string }) => (
                <option key={option.value} value={option.value}>
                  {option.value === 'rfd4' ? option.label : `${option.label} + RL`}
                </option>
              ))}
            </select>
          </Field>
        )}


        {(isPredictionWorkflow || isPeptideDesignWorkflow) && (
          <div className="runtime-seed-row">
            <Field
              label="Seed (optional)"
              hint="Default seed is 42 for Protenix and random for AlphaFold3."
            >
              <input
                type="number"
                min={0}
                value={seed ?? ''}
                onChange={(e) => {
                  const value = e.target.value;
                  const nextSeed = value === '' ? null : Math.max(0, Math.floor(Number(value) || 0));
                  onSeedChange(nextSeed);
                }}
                disabled={!canEditRuntimeIdentity}
                placeholder="42 (Protenix default)"
              />
            </Field>
            {normalizedBackend !== 'alphafold3' && normalizedBackend !== 'nesso' && (
              <label className="switch-field runtime-device-toggle">
                <input
                  type="checkbox"
                  checked={isLowVram}
                  onChange={(e) => onLowVramChange(e.target.checked)}
                  disabled={!canEditRuntimeIdentity}
                />
                <span>Low VRAM</span>
              </label>
            )}
          </div>
        )}

        {isRfd4Strategy && (
          <Field
            label="RFD4 binder spec (optional)"
            hint="Binder motif in JSON. Leave blank to infer it from the components."
          >
            <textarea
              rows={5}
              value={rfd4Spec}
              onChange={(e) => onRfd4SpecChange(e.target.value)}
              disabled={!canEditRuntimeIdentity}
              spellCheck={false}
              placeholder='{"motifs": [...]}'
            />
          </Field>
        )}

        {isPeptideDesignWorkflow && (
          <div className="peptide-runtime-layout">
            <section className="peptide-runtime-group">
              <div className="peptide-runtime-group-head">General</div>
              <div className="peptide-runtime-grid">
                <div className="peptide-settings-block">
                  <div className="peptide-settings-block-head">Backbone</div>
                  <div className={showReceptor ? 'peptide-settings-columns' : 'peptide-settings-columns peptide-settings-columns-3'}>
                    <Field label="Peptide Design Mode">
                      <select
                        value={peptideDesignMode}
                        onChange={(e) =>
                          onPeptideDesignModeChange((e.target.value as 'linear' | 'cyclic' | 'bicyclic') || 'linear')
                        }
                        disabled={!isEditable}
                      >
                        <option value="linear" disabled={hasPropertyObjective}>
                          Linear{hasPropertyObjective ? ' (turn off property ranking)' : ''}
                        </option>
                        <option value="cyclic" disabled={normalizedBackend === 'alphafold3'}>
                          Cyclic{normalizedBackend === 'alphafold3' ? ' (Protenix2Dock only)' : ''}
                        </option>
                        <option value="bicyclic" disabled={normalizedBackend === 'alphafold3'}>
                          Bicyclic{normalizedBackend === 'alphafold3' ? ' (Protenix2Dock only)' : ''}
                        </option>
                      </select>
                    </Field>
                    <Field
                      label="Peptide Chirality"
                      hint="D-peptides require a compatible docking engine."
                    >
                      <select
                        value={peptideChirality}
                        onChange={(e) =>
                          onPeptideChiralityChange((e.target.value as 'l' | 'd') || 'l')
                        }
                        disabled={!isEditable}
                      >
                        <option value="l">L-peptide (standard)</option>
                        <option
                          value="d"
                          disabled={!dChiralityAvailable || isPeptideOralDelivery}
                          title={!dChiralityAvailable
                            ? 'Both engines must support D-peptides'
                            : isPeptideOralDelivery
                              ? 'Permeability supports L-peptides only'
                              : undefined}
                        >
                          D-peptide
                        </option>
                      </select>
                    </Field>
                    <Field
                      label="Structure Mode"
                      hint="Choose a structural bias or let the model decide."
                    >
                      <select
                        value={peptideStructureMode}
                        onChange={(e) =>
                          onPeptideStructureModeChange(
                            (e.target.value as 'auto' | 'helix' | 'hairpin' | 'strand_loop') || 'auto'
                          )
                        }
                        disabled={!isEditable}
                      >
                        <option value="auto">Auto (no bias)</option>
                        <option value="helix">Helix</option>
                        <option value="hairpin">Hairpin</option>
                        <option value="strand_loop">Strand-loop</option>
                      </select>
                    </Field>
                    {showReceptor && (
                      <PeptideDockingField
                        value={peptideDockingMode}
                        chirality={peptideChirality}
                        onChange={onPeptideDockingModeChange}
                        disabled={!isEditable}
                      />
                    )}
                  </div>
                  <div className="peptide-objectives">
                    <div className="peptide-runtime-switch polar-help-label">
                      <label className="switch-field">
                        <input type="checkbox" checked={isPeptideOralDelivery} disabled={!isEditable}
                          onChange={(event) => onPeptideOralDeliveryChange(event.target.checked)} />
                        <span>Permeability</span>
                      </label>
                      <MetricHelp design oral version={2} />
                    </div>
                    <div className="peptide-runtime-switch polar-help-label">
                      <label className="switch-field">
                        <input type="checkbox" checked={isPeptideSolubility} disabled={!isEditable}
                          onChange={(event) => onPeptideSolubilityChange(event.target.checked)} />
                        <span>Solubility</span>
                      </label>
                      <MetricHelp design />
                    </div>
                  </div>
                  {isPeptideOralDelivery ? (
                    <div className="muted small peptide-runtime-backend-hint">
                      {engineShapesDesignObjectives(peptideProposerBackend)
                        ? `${isBicyclicMode ? 'Bicyclic' : 'Cyclic'} · ${isBicyclicMode ? ORAL_DELIVERY_BICYCLIC_MIN_LENGTH : ORAL_DELIVERY_MIN_LENGTH}–${ORAL_DELIVERY_MAX_LENGTH} residues · ${ORAL_DELIVERY_RESIDUES} base alphabet + selected non-natural residues${isBicyclicMode ? '. Cys anchors are added separately. The bicyclic profile is experimental.' : ''}`
                        : `${isBicyclicMode ? 'Bicyclic' : 'Cyclic'} · candidates are ranked by the permeability index; ${backendLabel(peptideProposerBackend)} keeps its own residue choices`}
                    </div>
                  ) : null}
                  <div className="peptide-structure-seed-row">
                  {!isPeptideOralDelivery && (
                  <div className="field peptide-structure-upload">
                  <span>Initial peptide structure (optional)</span>
                  <FileUploadInput
                    accept=".pdb,.cif,.mmcif"
                    fileName={peptideStructureUpload?.fileName}
                    fileMeta={peptideStructureUpload ? peptideStructureUpload.format.toUpperCase() : null}
                    placeholder="Upload PDB or mmCIF structure"
                    disabled={!isEditable || peptideChirality !== 'd'}
                    ariaLabel="Initial peptide structure (optional)"
                    onSelectFile={(file) => {
                      if (!file) return;
                      const format = file.name.toLowerCase().endsWith('.pdb') ? 'pdb' : 'cif';
                      setStructureUploadError(null);
                      file.text().then(
                        (content) => {
                          onPeptideStructureUploadChange({
                            fileName: file.name, format, content, chainId: '',
                          });
                        },
                        (err) => {
                          setStructureUploadError(
                            `Failed to read ${file.name}: ${err instanceof Error ? err.message : 'unknown error'}`
                          );
                        }
                      );
                    }}
                    onClear={peptideStructureUpload ? () => onPeptideStructureUploadChange(null) : undefined}
                  />
                  {structureUploadError ? (
                    <span className="field-error">{structureUploadError}</span>
                  ) : null}
                  </div>
                  )}
                  <label className="switch-field peptide-runtime-switch peptide-initial-seq-toggle">
                    <input
                      type="checkbox"
                      checked={isPeptideUseInitialSequence}
                      onChange={(e) => onPeptideUseInitialSequenceChange(e.target.checked)}
                      disabled={!isEditable}
                    />
                    <span>Seed from reference</span>
                    <span className="peptide-seed-info" onClick={(e) => e.preventDefault()}>
                      <InfoTip text="Start the first generation from this sequence." align="start" />
                    </span>
                </label>
                  {isPeptideOralDelivery && isPeptideUseInitialSequence ? (
                    <span className="muted small peptide-runtime-backend-hint">
                      The seed is mapped to {ORAL_DELIVERY_RESIDUES}, including pinned positions, then padded or trimmed to {effectiveDesignLength} residues.
                    </span>
                  ) : null}
                  </div>
                </div>
                <div className="peptide-settings-block">
                  <div className="peptide-settings-block-head">Length & residue pool</div>
                  <div className="peptide-length-nonnatural-row">
                    <div className="peptide-length-group">
                      <span className="peptide-length-label">
                        Peptide Length
                        <InfoTip text="Set Min and Max to the same value for a fixed length." align="start" />
                        {lengthLocked ? ' (fixed)' : ''}
                      </span>
                      <div className="peptide-range-pair">
                        <label className={`peptide-range-box${!isEditable ? ' is-disabled' : ''}`}>
                          <span className="peptide-range-prefix">Min</span>
                          <CommitNumberInput
                            min={isPeptideOralDelivery && peptideDesignMode !== 'bicyclic' ? ORAL_DELIVERY_MIN_LENGTH : peptideDesignMode === 'bicyclic' ? 8 : 5}
                            max={peptideLengthMax}
                            value={peptideLengthMin}
                            onCommit={(v) => onPeptideLengthRange(v, peptideLengthMax)}
                            disabled={!isEditable}
                          />
                        </label>
                        <span className="peptide-length-range-dash">–</span>
                        <label className={`peptide-range-box${!isEditable ? ' is-disabled' : ''}`}>
                          <span className="peptide-range-prefix">Max</span>
                          <CommitNumberInput
                            min={peptideLengthMin}
                            max={isPeptideOralDelivery ? ORAL_DELIVERY_MAX_LENGTH : 80}
                            value={peptideLengthMax}
                            onCommit={(v) => onPeptideLengthRange(peptideLengthMin, v)}
                            disabled={!isEditable}
                          />
                        </label>
                      </div>
                    </div>
                    <div className="peptide-residue-usage">
                      <span className="peptide-residue-usage-title">
                        Non-natural residue count
                        <InfoTip text="Extra substitutions per candidate. Set Max to 0 to use only fixed modifications." align="start" />
                      </span>
                      <div className="peptide-range-pair">
                        <label className={`peptide-range-box${residuePoolControlsDisabled || selectedNonNaturalCount === 0 ? ' is-disabled' : ''}`}>
                          <span className="peptide-range-prefix">Min</span>
                          <CommitNumberInput
                            min={0}
                            max={effectiveDesignLength}
                            value={peptideNonNaturalMin}
                            onCommit={(value) => {
                              const nextMin = clampNonNaturalLimit(value);
                              onPeptideNonNaturalRangeChange(nextMin, Math.max(nextMin, peptideNonNaturalMax));
                            }}
                            disabled={residuePoolControlsDisabled || selectedNonNaturalCount === 0}
                          />
                        </label>
                        <span className="peptide-length-range-dash">–</span>
                        <label className={`peptide-range-box${residuePoolControlsDisabled || selectedNonNaturalCount === 0 ? ' is-disabled' : ''}`}>
                          <span className="peptide-range-prefix">Max</span>
                          <CommitNumberInput
                            min={peptideNonNaturalMin}
                            max={effectiveDesignLength}
                            value={peptideNonNaturalMax}
                            onCommit={(value) => {
                              const nextMax = clampNonNaturalLimit(value);
                              onPeptideNonNaturalRangeChange(Math.min(peptideNonNaturalMin, nextMax), nextMax);
                            }}
                            disabled={residuePoolControlsDisabled || selectedNonNaturalCount === 0}
                          />
                        </label>
                      </div>
                    </div>
                  </div>
                <div className={`peptide-residue-config${residuePoolOpen ? " residue-pool-open" : ""}`}>
                  <button
                    type="button"
                    className="peptide-residue-config-head"
                    onClick={() => setResiduePoolOpen(!residuePoolOpen)}
                    aria-expanded={residuePoolOpen}
                  >
                    <span className="peptide-residue-config-chevron" aria-hidden="true">
                      {residuePoolOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </span>
                    <strong>Residue library</strong>
                    <span className="peptide-residue-selection-summary">
                      {!isPeptideOralDelivery && `${selectedNaturalCount} natural / `}{selectedNonNaturalCount} non-natural selected
                    </span>
                  </button>
                  {!hasPeptideResiduePool ? (
                    <div className="muted small peptide-runtime-backend-hint">
                      Edits apply to the next submission.
                    </div>
                  ) : null}
                  {residuePoolOpen && (
                  <div className="peptide-residue-pool" aria-label="Design residues">
                    {residueCatalogSections.filter((section) => !isPeptideOralDelivery || section.kind !== 'natural').map((section) => {
                      const sectionSelectedCount = section.entries.filter((entry) =>
                        selectedResidueKeySet.has(`${section.kind}:${entry.ccd}`)
                      ).length;
                      return (
                        <section className="peptide-residue-section" key={section.key}>
                          <div className="peptide-residue-section-head">
                            <strong>{section.title}</strong>
                            <span>{sectionSelectedCount}/{section.entries.length} selected</span>
                            <div className="peptide-residue-section-actions">
                            {section.kind === 'custom' ? (
                              <button
                                type="button"
                                className="btn btn-primary btn-compact"
                                onClick={() => openCustomResidueEditor()}
                                disabled={residuePoolControlsDisabled}
                              >
                                Add
                              </button>
                            ) : null}
                            <button
                              type="button"
                              className="btn btn-ghost btn-compact"
                              onClick={() => setResidueSectionSelection(section.kind, section.entries, true)}
                              disabled={residuePoolControlsDisabled || section.entries.length === 0}
                            >
                              Select all
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-compact"
                              onClick={() => setResidueSectionSelection(section.kind, section.entries, false)}
                              disabled={residuePoolControlsDisabled || section.entries.length === 0}
                            >
                              Select none
                            </button>
                          </div>
                        </div>
                        {section.entries.length > 0 ? (
                          <div className="peptide-residue-section-grid" role="list">
                            {section.entries.map((entry) => {
                              const kind: PeptideResiduePoolSelection['kind'] = section.kind;
                              const active = selectedResidueKeySet.has(`${kind}:${entry.ccd}`);
                              const placementStatus = residuePlacementStatusByKey.get(`${kind}:${entry.ccd}`);
                              const unavailable = placementStatus?.selectable === false;
                              const cardDisabled = residuePoolControlsDisabled;
                              const helpText = [entry.backboneLabel, placementStatus?.reason].filter(Boolean).join(' · ');
                              return (
                                <button
                                  key={`${kind}-${entry.ccd}`}
                                  type="button"
                                  role="listitem"
                                  className={`peptide-residue-card ${active ? 'active' : ''} ${kind === 'natural' ? 'natural' : ''} ${unavailable ? 'unavailable' : ''}`}
                                  onClick={() => toggleResiduePoolEntry(entry)}
                                  disabled={cardDisabled}
                                  aria-pressed={active}
                                  title={[entry.label, entry.ccd, entry.backboneLabel, placementStatus?.placement].filter(Boolean).join(' · ')}
                                >
                                  {helpText ? (
                                    <span className="peptide-residue-help" aria-label={helpText} onClick={(event) => event.stopPropagation()}>
                                      ?
                                      <span className="peptide-residue-tooltip">{helpText}</span>
                                    </span>
                                  ) : null}
                                  <div className="peptide-residue-preview" aria-hidden="true">
                                    {entry.smiles ? (
                                      <MemoLigand2DPreview smiles={entry.smiles} width={132} height={94} highlightQuery={entry.backboneHighlightQuery || AMINO_ACID_BACKBONE_SMARTS} />
                                    ) : (
                                      <div className="peptide-residue-preview-fallback">{entry.baseResidue}</div>
                                    )}
                                  </div>
                                  <div className="peptide-residue-meta">
                                    <span className="peptide-residue-code">{entry.baseResidue}</span>
                                    <span className="peptide-residue-name">{entry.label}</span>
                                    <span className="peptide-residue-ccd">{entry.ccd}</span>
                                  </div>
                                  {kind === 'custom' ? (
                                    <span className="peptide-residue-card-actions" onClick={(event) => event.stopPropagation()}>
                                      <button
                                        type="button"
                                        className="btn btn-ghost btn-compact"
                                        disabled={residuePoolControlsDisabled}
                                        onClick={() => {
                                          const libraryEntry = peptideCustomResidueLibrary.find((item) => normalizeCustomResidueCode(item.ccd) === entry.ccd);
                                          openCustomResidueEditor(libraryEntry);
                                        }}
                                      >
                                        Edit
                                      </button>
                                      <button
                                        type="button"
                                        className="btn btn-ghost btn-compact danger"
                                        disabled={residuePoolControlsDisabled || peptideFixedModifications?.some((mod) => mod.ccd === entry.ccd)}
                                        onClick={() => deleteCustomResidue(entry.ccd)}
                                      >
                                        Delete
                                      </button>
                                    </span>
                                  ) : null}
                                </button>
                              );
                            })}
                          </div>
                        ) : (
                          <div className="peptide-residue-section-empty">
                            {section.kind === 'custom' ? 'No custom residues yet.' : 'No saved residues.'}
                          </div>
                        )}
                        </section>
                      );
                    })}
                  </div>
                  )}
                </div>
                <CustomResidueEditorModal
                  isOpen={customEditorOpen}
                  fixedPosition={customFixedPosition}
                  userId={currentUserId ?? 'anon'}
                  editingCcd={customEditingCcd}
                  disabled={residuePoolControlsDisabled}
                  draftSmiles={customDraftSmiles}
                  draftName={customDraftName}
                  draftBaseResidue={customDraftBaseResidue}
                  draftBackbone={customDraftBackbone}
                  isDraftAmidated={customDraftAmidated}
                  saveError={fixedResidueError}
                  isDraftValid={customDraftValid}
                  autoStatus={customDraftAutoStatus}
                  slotErrors={customDraftSlotErrors}
                  armedSlot={armedBackboneSlot}
                  assignedIndices={assignedBackboneIndices}
                  backboneAtomLabels={backboneAtomLabels}
                  onAtomClick={handleBackboneAtomClick}
                  onResetBackbone={resetBackboneToAuto}
                  highlightColors={backboneHighlightColorOverride}
                  onSmilesChange={setCustomDraftSmiles}
                  onNameChange={setCustomDraftName}
                  onBaseResidueChange={setCustomDraftBaseResidue}
                  onAmidatedChange={setCustomDraftAmidated}
                  onArmSlot={(v) => setArmedBackboneSlot(v as typeof armedBackboneSlot)}
                  onSave={saveCustomResidueDraft}
                  onClose={closeCustomResidueEditor}
                />
                </div>
                <div className="peptide-settings-block">
                  <div className="peptide-settings-block-head">Sampling</div>
                  <div className="peptide-effort-row">
                    <div className="peptide-preset-row" role="group" aria-label="Sampling presets">
                  {PEPTIDE_EFFORT_PRESETS.map((preset) => {
                    const isActive =
                      peptideIterations === preset.iterations
                      && peptidePopulationSize === preset.populationSize
                      && peptideEliteSize === preset.eliteSize;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        className={`peptide-preset-chip${isActive ? ' active' : ''}`}
                        aria-pressed={isActive}
                        disabled={!isEditable}
                        title={`${preset.iterations} generations × ${preset.populationSize} candidates (elite ${preset.eliteSize}) ≈ ${preset.iterations * preset.populationSize} predictions`}
                        onClick={() => {
                          onPeptideIterationsChange(preset.iterations);
                          onPeptidePopulationSizeChange(preset.populationSize);
                          onPeptideEliteSizeChange(preset.eliteSize);
                        }}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
                  <p className="muted small peptide-effort-estimate">
                    ≈ {peptideIterations * peptidePopulationSize} predictions
                  </p>
                </div>
                <div className="peptide-settings-columns peptide-settings-columns-3">
                  <Field
                    label="Generations"
                    hint="Number of generations to run."
                  >
                    <CommitNumberInput
                      min={2}
                      max={100}
                      value={peptideIterations}
                      onCommit={onPeptideIterationsChange}
                      disabled={!isEditable}
                    />
                  </Field>
                  <Field
                    label="Population"
                    hint="Candidates evaluated per generation."
                  >
                    <CommitNumberInput
                      min={2}
                      max={100}
                      value={peptidePopulationSize}
                      onCommit={onPeptidePopulationSizeChange}
                      disabled={!isEditable}
                    />
                  </Field>
                  <Field
                    label="Elites"
                    hint="Parents selected for the next generation."
                  >
                    <CommitNumberInput
                      min={1}
                      max={Math.max(1, peptidePopulationSize - 1)}
                      value={peptideEliteSize}
                      onCommit={onPeptideEliteSizeChange}
                      disabled={!isEditable}
                    />
                  </Field>
                </div>
                </div>
                <div className="peptide-settings-block">
                  <div className="peptide-settings-block-head">Fixed positions</div>
                  <label className="field peptide-mask-field">
                  <span>Reference sequence</span>
                  <input
                    className="peptide-fixed-reference-input"
                    type="text"
                    value={normalizedInitialSequence}
                    onChange={(e) => onPeptideInitialSequenceChange(e.target.value)}
                    disabled={!isEditable}
                    placeholder={lengthLocked ? `${effectiveDesignLength} residues` : `Up to ${effectiveDesignLength} residues`}
                    spellCheck={false}
                  />
                  {maskZones ? (
                    <div className={`mask-zone-strip${maskZones.locked ? ' locked' : ''}`}>
                      <div className="mask-zone-row">
                        {maskZones.prefixLen > 0 ? (
                          <div className="mask-zone-seg mask-zone-fixed" title="Fixed head layout">
                            {Array.from({ length: maskZones.prefixLen }, (_, i) => (
                              <span key={`zone-head-${i}`} className="mask-cell mask-cell-locked">
                                <span className="mask-cell-letter">{maskZones.prefix[i]}</span>
                                <span className="mask-cell-pos">{i + 1}</span>
                              </span>
                            ))}
                          </div>
                        ) : null}
                        <div
                          className={`mask-zone-seg mask-zone-free${maskZones.locked ? ' locked' : ''}`}
                          title="Dashed positions are optional"
                        >
                          {Array.from({ length: maskZones.freeMax }, (_, i) => {
                            const position = maskZones.prefixLen + i + 1;
                            const refChar = normalizedInitialSequence[position - 1] || '';
                            const isFreeSlot = normalizedSequenceMask[position - 1] === 'X';
                            const pinned = !isFreeSlot;
                            const stretch = !maskZones.locked && i >= maskZones.freeMin;
                            const canFix = Boolean(refChar && refChar !== 'X') && isFreeSlot && !stretch;
                            if (pinned) {
                              return (
                                <span key={`zone-free-${position}`} className="mask-cell mask-cell-locked">
                                  <span className="mask-cell-letter">{normalizedSequenceMask[position - 1]}</span>
                                  <span className="mask-cell-pos">{position}</span>
                                </span>
                              );
                            }
                            return (
                              <button
                                key={`zone-free-${position}`}
                                type="button"
                                className={['mask-cell', stretch ? 'stretch' : '', !canFix ? 'open' : ''].filter(Boolean).join(' ')}
                                onClick={() => toggleMaskPosition(position)}
                                disabled={!isEditable || stretch || !canFix}
                                title={stretch
                                  ? `Position ${position} exists only in candidates longer than ${peptideLengthMin} aa`
                                  : canFix
                                    ? `Click to fix position ${position} at ${refChar}`
                                    : `Type residue ${position} in the reference sequence to fix it`}
                              >
                                <span className="mask-cell-letter">{refChar || '·'}</span>
                                <span className="mask-cell-pos">{position}</span>
                              </button>
                            );
                          })}
                        </div>
                        {maskZones.suffixLen > 0 ? (
                          <div className="mask-zone-seg mask-zone-fixed" title="Fixed tail anchor">
                            {Array.from({ length: maskZones.suffixLen }, (_, i) => (
                              <span key={`zone-tail-${i}`} className="mask-cell mask-cell-locked">
                                <span className="mask-cell-letter">{maskZones.suffix[i]}</span>
                                <span className="mask-cell-pos">{normalizedSequenceMask.length - maskZones.suffixLen + i + 1}</span>
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </div>
                      <p className="mask-zone-caption">
                        {maskZones.locked
                          ? `Fixed length · ${normalizedSequenceMask.length} aa`
                          : `${maskZones.freeMin}–${maskZones.freeMax} free positions · Dashed positions are optional.`}
                        {' '}Select a position to pin its reference residue.
                      </p>
                    </div>
                  ) : (
                  <div className="peptide-mask-rail" role="list" aria-label="Sequence mask positions">
                    {positions.map((position) => {
                      const residue = maskChars[position - 1] || 'X';
                      const fixed = residue !== 'X';
                      const referenceResidue = normalizedInitialSequence[position - 1] || '';
                      const canFixPosition = Boolean(referenceResidue && referenceResidue !== 'X');
                      return (
                        <button
                          key={`peptide-mask-${position}`}
                          type="button"
                          role="listitem"
                          className={`peptide-mask-dot ${fixed ? 'fixed' : ''} ${!canFixPosition ? 'empty' : ''}`}
                          onClick={() => toggleMaskPosition(position)}
                          disabled={!isEditable || !canFixPosition}
                          title={
                            fixed
                              ? `Position ${position} fixed at ${residue}`
                              : canFixPosition
                                ? `Click to fix position ${position} at ${referenceResidue}`
                                : `Add residue ${position} in the reference sequence before fixing it`
                          }
                        >
                          <span>{position}</span>
                          <strong>{fixed ? residue : canFixPosition ? referenceResidue : '·'}</strong>
                        </button>
                      );
                    })}
                  </div>
                  )}
                  {!maskZones && stretchVisual ? (
                    <p className="muted small">
                      {stretchVisual.freeMin}–{stretchVisual.freeMax} free positions · Dashed positions are optional.
                    </p>
                  ) : null}
                </label>
                <div className="peptide-settings-columns">
                <Field label="Excluded residues">
                  <div className="peptide-mask-rail peptide-excluded-rail" role="group" aria-label="Excluded amino acids">
                    {PEPTIDE_AA_LETTERS.filter((letter) => !isPeptideOralDelivery || ORAL_DELIVERY_RESIDUES.includes(letter)).map((letter) => {
                      const excluded = peptideExcludedAAs.includes(letter);
                      return (
                        <button
                          key={`peptide-excluded-${letter}`}
                          type="button"
                          className={`peptide-mask-dot${excluded ? ' excluded' : ''}`}
                          onClick={() => toggleExcludedAa(letter)}
                          disabled={!isEditable}
                          aria-pressed={excluded}
                          title={excluded ? `Free positions will never use ${letter}` : `Click to exclude ${letter} from free positions`}
                        >
                          <strong>{letter}</strong>
                        </button>
                      );
                    })}
                  </div>
                  <p className="muted small">
                    Exclusions apply only to free positions.
                  </p>
                </Field>
                <Field label="Fixed modifications">
                  <div className="peptide-fixed-mod-list">
                    {(peptideFixedModifications || []).map((mod, idx) => (
                      <div key={idx} className="peptide-fixed-mod-row">
                        <select
                          value={mod.position}
                          onChange={(e) => {
                            const next = [...(peptideFixedModifications || [])];
                            next[idx] = { ...next[idx], position: parseInt(e.target.value, 10) };
                            onPeptideFixedModificationsChange(next);
                          }}
                          disabled={fixedModificationsDisabled}
                        >
                          {Array.from({ length: Math.max(fixedPositionLimit, mod.position) }, (_, i) => i + 1).map((n) => (
                            <option key={n} value={n} disabled={(mod.custom?.cTerminalAmidated && !allowsAmidation(n)) || n > fixedPositionLimit || reservedAnchors.has(n) || (n !== mod.position && fixedPositions.has(n))}>{n}</option>
                          ))}
                        </select>
                        <select
                          aria-label={`Residue at position ${mod.position}`}
                          value={mod.ccd}
                          onChange={(e) => {
                            const ccd = e.target.value;
                            if (ccd === 'create-custom') {
                              openCustomResidueEditor(undefined, mod.position);
                              return;
                            }
                            const entry = customResidues.find((item) => item.ccd === ccd);
                            setFixedResidue(mod.position, ccd, customDefinition(entry));
                          }}
                          disabled={fixedModificationsDisabled}
                        >
                          <option value="create-custom">Create custom residue…</option>
                          {!fixedResidueChoices.some((entry) => entry.ccd === mod.ccd) && (
                            <option value={mod.ccd} disabled>{mod.ccd} — unavailable</option>
                          )}
                          {fixedResidueChoices.map((entry) => (
                            <option key={entry.ccd} value={entry.ccd} disabled={entry.cTerminalAmidated && !allowsAmidation(mod.position)}>
                              {entry.ccd} — {entry.label} ({entry.group})
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="btn btn-ghost btn-compact danger"
                          aria-label={`Remove modification at position ${mod.position}`}
                          onClick={() => onPeptideFixedModificationsChange((peptideFixedModifications || []).filter((_, i) => i !== idx))}
                          disabled={fixedModificationsDisabled}
                        >✕</button>
                      </div>
                    ))}
                    <div className="peptide-fixed-mod-actions">
                      <button
                        type="button"
                        className="btn btn-ghost btn-compact"
                        onClick={() => availablePosition && setFixedResidue(availablePosition, 'NLE')}
                        disabled={fixedModificationsDisabled || !availablePosition}
                      >
                        + Add
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-compact"
                        onClick={() => availablePosition && openCustomResidueEditor(undefined, availablePosition)}
                        disabled={fixedModificationsDisabled || !availablePosition}
                      >
                        + Custom residue
                      </button>
                    </div>
                  </div>
                </Field>
                </div>
                </div>
              </div>
              {!isPeptideOralDelivery && normalizedInitialSequence.length > effectiveDesignLength && (
                <p className="muted small">
                  {normalizedInitialSequence.length} residues entered · Maximum {effectiveDesignLength}
                </p>
              )}
            </section>

            {isBicyclicMode && (
              <section className="peptide-runtime-group peptide-runtime-group-bicyclic">
                <div className="peptide-runtime-group-headline">
                  <div className="peptide-runtime-group-head">
                    Bicyclic Specific
                    <InfoTip text="Choose a linker and three Cys positions." align="start" />
                  </div>
                  <span className="peptide-runtime-chip">Bicyclic</span>
                </div>
                <div className="peptide-bicyclic-layout">
                  <div className="field peptide-linker-field peptide-linker-field-compact">
                    <span>Linker Type</span>
                    <div className="peptide-linker-gallery peptide-linker-gallery-compact">
                      {BICYCLIC_LINKERS.map((linker) => (
                        <button
                          key={linker.type}
                          type="button"
                          className={`peptide-linker-card ${peptideBicyclicLinkerCcd === linker.type ? 'active' : ''}`}
                          onClick={() => onPeptideBicyclicLinkerCcdChange(linker.type)}
                          disabled={!isEditable}
                          aria-pressed={peptideBicyclicLinkerCcd === linker.type}
                          aria-label={`Select ${linker.type} linker`}
                          title={`${linker.type} · ${linker.smiles}`}
                        >
                          <div className="peptide-linker-card-preview" aria-hidden="true">
                            <MemoLigand2DPreview smiles={linker.smiles} width={208} height={158} />
                          </div>
                          <div className="peptide-linker-card-name">{linker.name}</div>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="peptide-bicyclic-divider" aria-hidden="true" />

                  <div className="peptide-bicyclic-main">
                    <div className="peptide-bicyclic-top-control">
                      <div className="field">
                        <span>
                          Cys Layout
                          <InfoTip
                            text="Position the three Cys anchors across lengths."
                            align="start"
                          />
                        </span>
                        <div className="peptide-cys-mode-seg" role="group" aria-label="Cys layout mode">
                          {([
                            { key: 'auto' as CysLayoutMode, label: 'Auto', title: 'Place Cys at the start, middle and end.' },
                            { key: 'ring' as CysLayoutMode, label: 'Ring sizes', title: 'Keep both rings fixed and vary the N-terminal flank.' },
                            { key: 'ratio' as CysLayoutMode, label: 'Ratio', title: 'Scale anchor positions with peptide length.' },
                            { key: 'absolute' as CysLayoutMode, label: 'Absolute', title: 'Set exact positions at a fixed length.' }
                          ]).map((mode) => (
                            <button
                              key={mode.key}
                              type="button"
                              className={`peptide-cys-mode-btn ${peptideBicyclicCysLayout === mode.key ? 'active' : ''}`}
                              onClick={() => onPeptideBicyclicCysLayoutChange(mode.key)}
                              disabled={!isEditable}
                              aria-pressed={peptideBicyclicCysLayout === mode.key}
                              title={mode.title}
                            >
                              {mode.label}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>
                    <div className="peptide-runtime-grid peptide-runtime-grid-controls">
                      <label className="switch-field peptide-runtime-switch">
                        <input
                          type="checkbox"
                          checked={isPeptideBicyclicFixTerminalCys}
                          onChange={(e) => onPeptideBicyclicFixTerminalCysChange(e.target.checked)}
                          disabled={!isEditable || cysPositionAuto || peptideBicyclicCysLayout === 'ring'}
                        />
                        <span>Fix Terminal Cys</span>
                      </label>
                      <label className="switch-field peptide-runtime-switch">
                        <input
                          type="checkbox"
                          checked={!isPeptideOralDelivery && isPeptideBicyclicIncludeExtraCys}
                          onChange={(e) => onPeptideBicyclicIncludeExtraCysChange(e.target.checked)}
                          disabled={!isEditable || isPeptideOralDelivery}
                        />
                        <span>Allow Extra Cys</span>
                      </label>
                    </div>

                    {peptideBicyclicCysLayout === 'ring' && (
                      <div className="peptide-cys-params">
                        <label className="field peptide-cys-param">
                          <span>Ring 1 <em>residues between Cys 1-2</em></span>
                          <CommitNumberInput
                            min={1}
                            max={40}
                            value={peptideBicyclicRing1}
                            onCommit={(v) => onPeptideBicyclicRingChange(v, peptideBicyclicRing2)}
                            disabled={!isEditable}
                          />
                        </label>
                        <label className="field peptide-cys-param">
                          <span>Ring 2 <em>residues between Cys 2-3</em></span>
                          <CommitNumberInput
                            min={1}
                            max={40}
                            value={peptideBicyclicRing2}
                            onCommit={(v) => onPeptideBicyclicRingChange(peptideBicyclicRing1, v)}
                            disabled={!isEditable}
                          />
                        </label>
                      </div>
                    )}

                    {peptideBicyclicCysLayout === 'ratio' && (
                      <div className="peptide-cys-params peptide-cys-params-ratio">
                        {([
                          { key: 1, label: 'Cys 1', value: peptideBicyclicRatio1, pct3: undefined },
                          { key: 2, label: 'Cys 2', value: peptideBicyclicRatio2, pct3: undefined },
                          ...(isPeptideBicyclicFixTerminalCys
                            ? []
                            : [{ key: 3, label: 'Cys 3', value: peptideBicyclicRatio3, pct3: peptideBicyclicRatio3 }])
                        ]).map((slider) => (
                          <label className="field peptide-cys-param peptide-ratio-slider-field" key={slider.key}>
                            <span>{slider.label} <em>at % of peptide length</em></span>
                            <div className="peptide-ratio-slider-row">
                              <input
                                type="range"
                                min={0}
                                max={100}
                                value={slider.value}
                                onChange={(e) => {
                                  const v = Math.floor(Number(e.target.value) || 0);
                                  if (slider.key === 1) onPeptideBicyclicRatioChange(v, peptideBicyclicRatio2, slider.pct3);
                                  else if (slider.key === 2) onPeptideBicyclicRatioChange(peptideBicyclicRatio1, v, slider.pct3);
                                  else onPeptideBicyclicRatioChange(peptideBicyclicRatio1, peptideBicyclicRatio2, v);
                                }}
                                disabled={!isEditable}
                              />
                              <strong>{slider.value}%</strong>
                            </div>
                          </label>
                        ))}
                      </div>
                    )}

                    {!cysPositionAuto && peptideLengthMin !== peptideLengthMax && (
                      <PeptideCysSpectrum
                        lengthMin={Math.min(peptideLengthMin, peptideLengthMax)}
                        lengthMax={Math.max(peptideLengthMin, peptideLengthMax)}
                        resolve={spectrumResolver}
                        referenceLength={cysReferenceLength}
                      />
                    )}

                    <div className={`peptide-runtime-grid peptide-runtime-grid-cys ${cysPositionAuto ? 'is-disabled' : ''}`}>
                      <div className="field peptide-cys-picker-field">
                        <span>
                          {peptideBicyclicCysLayout === 'absolute'
                            ? 'Cys Positions'
                            : `Cys Positions - preview at ${cysReferenceLength} aa`}
                        </span>
                        <div className="peptide-cys-slot-tabs" role="tablist" aria-label="Cysteine slots">
                          {([
                            { key: 'cys1' as CysSlot, label: 'Cys 1' },
                            { key: 'cys2' as CysSlot, label: 'Cys 2' },
                            { key: 'cys3' as CysSlot, label: 'Cys 3' }
                          ]).map((slot) => {
                            const disabled = peptideBicyclicCysLayout === 'absolute'
                              && slot.key === 'cys3' && isPeptideBicyclicFixTerminalCys;
                            const assigned = cysSlotValueMap[slot.key];
                            return (
                              <button
                                key={slot.key}
                                type="button"
                                className={`peptide-cys-slot-tab ${
                                  activeCysSlot === slot.key ? 'active' : ''
                                } ${slot.key}`}
                                onClick={() => setActiveCysSlot(slot.key)}
                                disabled={disabled}
                                title={disabled ? 'Cys 3 is fixed to terminal residue.' : ''}
                              >
                                <span>{slot.label}</span>
                                <strong>{assigned}</strong>
                              </button>
                            );
                          })}
                        </div>
                        <div className="peptide-position-rail" role="list" aria-label="Peptide positions">
                          {positions.map((position) => {
                            const marks: CysSlot[] = [];
                            if (cysSlotValueMap.cys1 === position) marks.push('cys1');
                            if (cysSlotValueMap.cys2 === position) marks.push('cys2');
                            if (cysSlotValueMap.cys3 === position) marks.push('cys3');
                            const markClass = marks.length > 0 ? marks[0] : '';
                            const disabledByRange = position > cysSlotMaxMap[activeCysSlot];
                            const disabledByFixedCys3 = activeCysSlot === 'cys3' && isPeptideBicyclicFixTerminalCys;
                            const previewOnly = peptideBicyclicCysLayout !== 'absolute';
                            const disabled = !isEditable || cysPositionAuto || previewOnly || disabledByRange || disabledByFixedCys3;
                            return (
                              <button
                                key={`peptide-position-${position}`}
                                type="button"
                                role="listitem"
                                className={`peptide-position-dot ${markClass} ${
                                  marks.includes(activeCysSlot) ? 'active-slot' : ''
                                }`}
                                onClick={() => assignCysPosition(activeCysSlot, position)}
                                disabled={disabled}
                                title={marks.length > 0 ? `Assigned: ${marks.join(', ')}` : `Position ${position}`}
                              >
                                {position}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                    {cysLayoutError && (
                      <p className="peptide-cys-feedback is-error" role="alert">
                        {cysLayoutError}
                        {peptideBicyclicCysLayout === 'absolute' && rangeIsOpen && (
                          <button
                            type="button"
                            className="btn btn-ghost btn-compact peptide-cys-pin-length"
                            onClick={() => onPeptideLengthRange(cysReferenceLength, cysReferenceLength)}
                            disabled={!isEditable}
                          >
                            Pin length to {cysReferenceLength} aa
                          </button>
                        )}
                      </p>
                    )}
                    {!cysLayoutError && cysLayoutNotice && (
                      <p className="peptide-cys-feedback is-notice">{cysLayoutNotice}</p>
                    )}
                    {cysPositionAuto && (
                      <p className="muted small">Cys positions are optimized during design.</p>
                    )}
                    {peptideBicyclicCysLayout === 'ring' && (
                      <p className="muted small">
                        Only the N-terminal flank varies.
                      </p>
                    )}
                    {peptideBicyclicCysLayout === 'ratio' && (
                      <p className="muted small">
                        Ring sizes scale with length.
                      </p>
                    )}
                    {!cysPositionAuto && isPeptideBicyclicFixTerminalCys && peptideBicyclicCysLayout !== 'ring' && (
                      <p className="muted small">Cys 3 stays at the C-terminus.</p>
                    )}
                  </div>
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
