import { useCallback, useEffect, useMemo, useRef } from 'react';
import type { Dispatch, MutableRefObject, SetStateAction } from 'react';
import type {
  CustomCcdMoleculeInput,
  Project,
  ProjectTask,
  ProteinTemplateUpload,
} from '../../types/models';
import type { AffinityPersistedUploads } from '../../hooks/useAffinityWorkflow';
import type { ConstraintResiduePick } from '../../components/project/ConstraintEditor';
import { loadProjectIntoWorkspace } from './projectLoadController';
import { workspaceLoadSearchKey } from './projectLoadHelpers';
import type { ProjectWorkspaceDraft, WorkspaceTab } from './workspaceTypes';

interface UseProjectWorkspaceLoaderOptions<TDraft extends ProjectWorkspaceDraft> {
  entryRoutingResolved: boolean;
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
  setWorkspaceTab: Dispatch<SetStateAction<WorkspaceTab>>;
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
  setPickedResidue: Dispatch<SetStateAction<ConstraintResiduePick | null>>;
  setProject: Dispatch<SetStateAction<Project | null>>;
}

export function useProjectWorkspaceLoader<TDraft extends ProjectWorkspaceDraft>({
  entryRoutingResolved,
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
}: UseProjectWorkspaceLoaderOptions<TDraft>): () => Promise<void> {
  const latestLocationSearchRef = useRef(locationSearch);
  useEffect(() => {
    latestLocationSearchRef.current = locationSearch;
  }, [locationSearch]);

  const loadContextSearchKey = useMemo(() => workspaceLoadSearchKey(locationSearch), [locationSearch]);
  const loadSeqRef = useRef(0);

  const loadProject = useCallback(async () => {
    const seq = (loadSeqRef.current += 1);
    await loadProjectIntoWorkspace({
      projectId,
      locationSearch: latestLocationSearchRef.current,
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
      isStale: () => seq !== loadSeqRef.current,
    });
  }, [
    projectId,
    loadContextSearchKey,
    requestNewTask,
    sessionUserId,
    setLoading,
    setSaving,
    setSubmitting,
    setError,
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
  ]);

  useEffect(() => {
    if (!entryRoutingResolved) return;
    void loadProject();
  }, [entryRoutingResolved, loadProject]);

  return loadProject;
}
