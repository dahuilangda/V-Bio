import type { Dispatch, MutableRefObject, SetStateAction } from 'react';
import type { CustomCcdMoleculeInput, ProteinTemplateUpload, Project, ProjectTask } from '../../types/models';
import type { AffinityPersistedUploads } from '../../hooks/useAffinityWorkflow';
import { loadProjectFlow } from './projectLoadFlow';

interface DraftLike {
  taskName: string;
  taskSummary: string;
  backend: string;
  use_msa: boolean;
  color_mode: string;
  inputConfig: any;
}

export async function loadProjectIntoWorkspace<TDraft extends DraftLike>(params: {
  projectId: string;
  locationSearch: string;
  requestNewTask: boolean;
  sessionUserId?: string;
  setLoading: Dispatch<SetStateAction<boolean>>;
  setSaving: Dispatch<SetStateAction<boolean>>;
  setSubmitting: Dispatch<SetStateAction<boolean>>;
  setError: Dispatch<SetStateAction<string | null>>;
  setLoadWarning: Dispatch<SetStateAction<string | null>>;
  setProjectTasks: Dispatch<SetStateAction<ProjectTask[]>>;
  setWorkspaceTab: Dispatch<SetStateAction<any>>;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
  setSavedDraftFingerprint: Dispatch<SetStateAction<string>>;
  setSavedComputationFingerprint: Dispatch<SetStateAction<string>>;
  setSavedTemplateFingerprint: Dispatch<SetStateAction<string>>;
  setSavedAffinityUploadsFingerprint: Dispatch<SetStateAction<string>>;
  setRunMenuOpen: Dispatch<SetStateAction<boolean>>;
  setProteinTemplates: Dispatch<SetStateAction<Record<string, ProteinTemplateUpload>>>;
  setCustomResidueLibrary: Dispatch<SetStateAction<CustomCcdMoleculeInput[]>>;
  setTaskProteinTemplates: Dispatch<SetStateAction<Record<string, Record<string, ProteinTemplateUpload>>>>;
  setTaskAffinityUploads: Dispatch<SetStateAction<Record<string, AffinityPersistedUploads>>>;
  setActiveConstraintId: Dispatch<SetStateAction<string | null>>;
  setSelectedContactConstraintIds: Dispatch<SetStateAction<string[]>>;
  constraintSelectionAnchorRef: MutableRefObject<string | null>;
  setSelectedConstraintTemplateComponentId: Dispatch<SetStateAction<string | null>>;
  setPickedResidue: Dispatch<SetStateAction<any>>;
  setProject: Dispatch<SetStateAction<Project | null>>;
  isStale?: () => boolean;
}): Promise<void> {
  const {
    projectId,
    locationSearch,
    requestNewTask,
    sessionUserId,
    setLoading,
    setSaving,
    setSubmitting,
    setError,
    setLoadWarning,
    setProjectTasks,
    setWorkspaceTab,
    setDraft,
    setSavedDraftFingerprint,
    setSavedComputationFingerprint,
    setSavedTemplateFingerprint,
    setSavedAffinityUploadsFingerprint,
    setRunMenuOpen,
    setProteinTemplates,
    setCustomResidueLibrary,
    setTaskProteinTemplates,
    setTaskAffinityUploads,
    setActiveConstraintId,
    setSelectedContactConstraintIds,
    constraintSelectionAnchorRef,
    setSelectedConstraintTemplateComponentId,
    setPickedResidue,
    setProject,
    isStale,
  } = params;

  setLoading(true);
  setSaving(false);
  setSubmitting(false);
  setError(null);
  setLoadWarning(null);

  try {
    const loaded = await loadProjectFlow({
      projectId,
      locationSearch,
      requestNewTask,
      sessionUserId,
    });
    if (isStale?.()) return;

    if (loaded.suggestedWorkspaceTab) {
      setWorkspaceTab(loaded.suggestedWorkspaceTab);
    }

    setDraft(loaded.draft as unknown as TDraft);
    setSavedDraftFingerprint(loaded.savedDraftFingerprint);
    setSavedComputationFingerprint(loaded.savedComputationFingerprint);
    setSavedTemplateFingerprint(loaded.savedTemplateFingerprint);
    setSavedAffinityUploadsFingerprint(loaded.savedAffinityUploadsFingerprint);
    setRunMenuOpen(false);
    setProteinTemplates(loaded.proteinTemplates);
    setCustomResidueLibrary(loaded.customResidueLibrary);
    setTaskProteinTemplates(loaded.taskProteinTemplates);
    setTaskAffinityUploads(loaded.taskAffinityUploads);
    setLoadWarning(loaded.loadWarning);
    setActiveConstraintId(loaded.activeConstraintId);
    setSelectedContactConstraintIds([]);
    constraintSelectionAnchorRef.current = null;
    setSelectedConstraintTemplateComponentId(loaded.selectedConstraintTemplateComponentId);
    setPickedResidue(null);
    setProject(loaded.project);
    setProjectTasks(loaded.projectTasks);
  } catch (err) {
    if (!isStale?.()) {
      setError(err instanceof Error ? err.message : 'Failed to load project.');
    }
  } finally {
    if (!isStale?.()) {
      setLoading(false);
    }
  }
}
