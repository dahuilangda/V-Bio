import { useCallback, useRef, useState } from 'react';
import type { CustomCcdMoleculeInput, InputComponent, Project, ProjectTask, ProteinTemplateUpload } from '../../types/models';
import type { ConstraintResiduePick } from '../../components/project/ConstraintEditor';
import { useTaskAttachmentCache } from './useTaskAttachmentCache';
import { useProjectPaneLayouts } from './useProjectPaneLayouts';
import type { RunNotice } from './runControls';
import type { ProjectWorkspaceDraft, WorkspaceTab } from './workspaceTypes';

export function useProjectDetailLocalState() {
  const [project, setProject] = useState<Project | null>(null);
  const [projectTasks, setProjectTasks] = useState<ProjectTask[]>([]);
  const [draft, setDraft] = useState<ProjectWorkspaceDraft | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resultError, setResultError] = useState<string | null>(null);
  const [loadWarning, setLoadWarning] = useState<string | null>(null);
  const [runRedirectTaskId, setRunRedirectTaskId] = useState<string | null>(null);
  const [runNotice, setRunNotice] = useState<RunNotice | null>(null);
  const [showFloatingRunButton, setShowFloatingRunButton] = useState(false);
  const [structureText, setStructureText] = useState('');
  const [structureFormat, setStructureFormat] = useState<'cif' | 'pdb'>('cif');
  const [structureTaskId, setStructureTaskId] = useState<string | null>(null);
  const [statusInfo, setStatusInfo] = useState<Record<string, unknown> | null>(null);
  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceTab>('results');
  const [savedDraftFingerprint, setSavedDraftFingerprint] = useState('');
  const [savedComputationFingerprint, setSavedComputationFingerprint] = useState('');
  const [savedTemplateFingerprint, setSavedTemplateFingerprint] = useState('');
  const [savedAffinityUploadsFingerprint, setSavedAffinityUploadsFingerprint] = useState('');
  const [runMenuOpen, setRunMenuOpen] = useState(false);
  const [proteinTemplates, setProteinTemplates] = useState<Record<string, ProteinTemplateUpload>>({});
  const [customResidueLibrary, setCustomResidueLibrary] = useState<CustomCcdMoleculeInput[]>([]);
  const {
    taskProteinTemplates,
    setTaskProteinTemplates,
    taskAffinityUploads,
    setTaskAffinityUploads,
    rememberTemplatesForTaskRow,
    rememberAffinityUploadsForTaskRow
  } = useTaskAttachmentCache();
  const [pickedResidue, setPickedResidue] = useState<ConstraintResiduePick | null>(null);
  const [activeConstraintId, setActiveConstraintId] = useState<string | null>(null);
  const [selectedContactConstraintIds, setSelectedContactConstraintIds] = useState<string[]>([]);
  const [selectedConstraintTemplateComponentId, setSelectedConstraintTemplateComponentId] = useState<string | null>(null);
  const constraintPickSlotRef = useRef<Record<string, 'first' | 'second'>>({});
  // State mirror of constraintPickSlotRef so the active endpoint (Atom 1 / Atom 2) can
  // render reactively. The ref stays the source of truth for imperative pick logic
  // (avoids stale closures); updateConstraintPickSlot keeps both in sync.
  const [constraintPickSlot, setConstraintPickSlotState] = useState<Record<string, 'first' | 'second'>>({});
  const updateConstraintPickSlot = useCallback(
    (updater: (prev: Record<string, 'first' | 'second'>) => Record<string, 'first' | 'second'>) => {
      constraintPickSlotRef.current = updater(constraintPickSlotRef.current);
      setConstraintPickSlotState(constraintPickSlotRef.current);
    },
    []
  );
  const constraintSelectionAnchorRef = useRef<string | null>(null);
  const statusRefreshInFlightRef = useRef<Set<string>>(new Set());
  const submitInFlightRef = useRef(false);
  const runRedirectTimerRef = useRef<number | null>(null);
  const runNoticeTimerRef = useRef<number | null>(null);
  const runActionRef = useRef<HTMLDivElement | null>(null);
  const topRunButtonRef = useRef<HTMLButtonElement | null>(null);
  const [activeComponentId, setActiveComponentId] = useState<string | null>(null);
  const [sidebarTypeOpen, setSidebarTypeOpen] = useState<Record<InputComponent['type'], boolean>>({
    protein: true,
    ligand: false,
    dna: false,
    rna: false
  });
  const [sidebarConstraintsOpen, setSidebarConstraintsOpen] = useState(true);
  const paneLayouts = useProjectPaneLayouts();

  return {
    project,
    setProject,
    projectTasks,
    setProjectTasks,
    draft,
    setDraft,
    loading,
    setLoading,
    saving,
    setSaving,
    submitting,
    setSubmitting,
    error,
    setError,
    resultError,
    setResultError,
    loadWarning,
    setLoadWarning,
    runRedirectTaskId,
    setRunRedirectTaskId,
    runNotice,
    setRunNotice,
    showFloatingRunButton,
    setShowFloatingRunButton,
    structureText,
    setStructureText,
    structureFormat,
    setStructureFormat,
    structureTaskId,
    setStructureTaskId,
    statusInfo,
    setStatusInfo,
    workspaceTab,
    setWorkspaceTab,
    savedDraftFingerprint,
    setSavedDraftFingerprint,
    savedComputationFingerprint,
    setSavedComputationFingerprint,
    savedTemplateFingerprint,
    setSavedTemplateFingerprint,
    savedAffinityUploadsFingerprint,
    setSavedAffinityUploadsFingerprint,
    runMenuOpen,
    setRunMenuOpen,
    proteinTemplates,
    setProteinTemplates,
    customResidueLibrary,
    setCustomResidueLibrary,
    taskProteinTemplates,
    setTaskProteinTemplates,
    taskAffinityUploads,
    setTaskAffinityUploads,
    rememberTemplatesForTaskRow,
    rememberAffinityUploadsForTaskRow,
    pickedResidue,
    setPickedResidue,
    activeConstraintId,
    setActiveConstraintId,
    selectedContactConstraintIds,
    setSelectedContactConstraintIds,
    selectedConstraintTemplateComponentId,
    setSelectedConstraintTemplateComponentId,
    constraintPickSlotRef,
    constraintPickSlot,
    updateConstraintPickSlot,
    constraintSelectionAnchorRef,
    statusRefreshInFlightRef,
    submitInFlightRef,
    runRedirectTimerRef,
    runNoticeTimerRef,
    runActionRef,
    topRunButtonRef,
    activeComponentId,
    setActiveComponentId,
    sidebarTypeOpen,
    setSidebarTypeOpen,
    sidebarConstraintsOpen,
    setSidebarConstraintsOpen,
    ...paneLayouts
  };
}
