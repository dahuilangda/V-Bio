import { fetchTaskProteinTemplates } from '../../api/backendApi';
import {
  getProjectAccessInfo,
  getProjectById,
  getProjectTaskById,
  listProjectTasksCompact,
  listProjectTasksForList,
  sanitizeProjectForTaskShare
} from '../../api/supabaseLite';
import type { AffinityPersistedUploads } from '../../hooks/useAffinityWorkflow';
import type { CustomCcdMoleculeInput, Project, ProjectInputConfig, ProjectTask, ProteinTemplateUpload } from '../../types/models';
import { normalizeAffinityBackend } from '../apiAccessHelpers';
import { pocketOptionsWithRestoredTemplate } from '../../utils/peptidePocket';
import { loadProjectInputConfig, loadProjectUiState } from '../../utils/projectInputs';
import { extractProteinChainSequences } from '../../utils/structureParser';
import { loadTemplateBlobs } from '../../utils/templateBlobStore';
import { getWorkflowDefinition, isPredictionLikeWorkflowKey } from '../../utils/workflows';
import { resolveRestoredEditorState, resolveTaskSnapshotContext } from './projectLoadHelpers';
import { enrichPeptideResiduePoolFromLibrary } from './peptideCustomResidues';
import {
  defaultConfigFromProject,
  mergeTaskSnapshotIntoConfig,
  readTaskAffinityUploads,
  readTaskProteinTemplates,
  resolveAffinityUploadStorageTaskRowId,
} from './projectTaskSnapshot';
import {
  createAffinityUploadsFingerprint,
  createComputationFingerprint,
  createDraftFingerprint,
  createProteinTemplatesFingerprint,
  filterConstraintsByBackend,
  hasProteinTemplates,
  hasRecordData,
  normalizePredictionBackend,
  sortProjectTasks,
} from './projectDraftUtils';
import {
  asRecord,
  asString
} from '../projectTasks/recordReaders';


function hasLeadOptResultPayload(value: unknown): boolean {
  const row = asRecord(value);
  const confidence = asRecord(row.confidence);
  const leadOptMmp = asRecord(confidence.lead_opt_mmp);
  const queryResult = asRecord(leadOptMmp.query_result);
  const leadOptMeta = asRecord(asRecord(row.properties).lead_opt_list);
  const metaPredictionSummary = asRecord(leadOptMeta.prediction_summary);

  const queryId =
    asString(leadOptMmp.query_id || queryResult.query_id).trim() ||
    asString(leadOptMeta.query_id).trim();
  if (queryId) return true;

  const enumeratedCandidates = Array.isArray(leadOptMmp.enumerated_candidates)
    ? leadOptMmp.enumerated_candidates
    : [];
  if (enumeratedCandidates.length > 0) return true;

  const predictionBySmiles = asRecord(leadOptMmp.prediction_by_smiles);
  if (Object.keys(predictionBySmiles).length > 0) return true;

  const candidateCount = Number(leadOptMeta.candidate_count);
  if (Number.isFinite(candidateCount) && candidateCount > 0) return true;

  const bucketCount = Number(leadOptMeta.bucket_count);
  if (Number.isFinite(bucketCount) && bucketCount > 0) return true;

  const metaCandidates = Array.isArray(leadOptMeta.enumerated_candidates)
    ? leadOptMeta.enumerated_candidates
    : [];
  if (metaCandidates.length > 0) return true;

  const metaPredictionBySmiles = asRecord(leadOptMeta.prediction_by_smiles);
  if (Object.keys(metaPredictionBySmiles).length > 0) return true;

  const predictionTotal = Number(metaPredictionSummary.total);
  if (Number.isFinite(predictionTotal) && predictionTotal > 0) return true;

  return false;
}

export interface LoadedDraftFields {
  taskName: string;
  taskSummary: string;
  backend: string;
  use_msa: boolean;
  msa_mode: 'none' | 'uniref' | 'env';
  color_mode: string;
  inputConfig: ProjectInputConfig;
}

export interface ProjectLoadFlowResult {
  project: Project;
  projectTasks: ProjectTask[];
  draft: LoadedDraftFields;
  savedDraftFingerprint: string;
  savedComputationFingerprint: string;
  savedTemplateFingerprint: string;
  savedAffinityUploadsFingerprint: string;
  proteinTemplates: Record<string, ProteinTemplateUpload>;
  customResidueLibrary: CustomCcdMoleculeInput[];
  taskProteinTemplates: Record<string, Record<string, ProteinTemplateUpload>>;
  taskAffinityUploads: Record<string, AffinityPersistedUploads>;
  loadWarning: string | null;
  activeConstraintId: string | null;
  selectedConstraintTemplateComponentId: string | null;
  suggestedWorkspaceTab: 'results' | 'components' | 'basics' | null;
}

export async function loadProjectFlow(params: {
  projectId: string;
  locationSearch: string;
  requestNewTask: boolean;
  sessionUserId?: string;
}): Promise<ProjectLoadFlowResult> {
  const { projectId, locationSearch, requestNewTask, sessionUserId } = params;

  const next = await getProjectById(projectId);
  if (!next || next.deleted_at) {
    throw new Error('Project not found or already deleted.');
  }
  const accessInfo =
    sessionUserId
      ? await getProjectAccessInfo(projectId, sessionUserId, next.user_id)
      : { scope: 'owner' as const, accessLevel: 'owner' as const, taskIds: [], editableTaskIds: [] };
  if (sessionUserId && !accessInfo.scope) {
    throw new Error('You do not have permission to access this project.');
  }
  const projectAccessScope = accessInfo.scope || 'owner';

  const activeTaskId = (next.task_id || '').trim();
  const workflowDef = getWorkflowDefinition(next.task_type);
  const isPredictionLikeWorkflow = isPredictionLikeWorkflowKey(workflowDef.key);
  // Docking keeps its stored backend (protenix default since creation) instead of
  // forcing 'boltz', so the user's engine choice survives a reload.
  const normalizedBackend = workflowDef.key === 'affinity'
    ? normalizeAffinityBackend(next.backend)
    : normalizePredictionBackend(next.backend);
  const query = new URLSearchParams(locationSearch);
  const requestedTab = String(query.get('tab') || '').trim().toLowerCase();
  const requestedTaskRowId = String(query.get('task_row_id') || '').trim();
  const shouldIncludeTaskComponents =
    workflowDef.key === 'lead_optimization'
      ? requestNewTask || requestedTab === 'components' || requestedTab === 'constraints'
      : requestNewTask || requestedTab === 'components' || requestedTab === 'constraints' || !requestedTab;
  const shouldIncludeTaskConfidence =
    workflowDef.key === 'lead_optimization'
      ? false
      : workflowDef.key === 'peptide_design'
      ? requestedTab === 'results' || !requestedTab || Boolean(requestedTaskRowId)
      : true;
  const shouldIncludeLeadOptCandidatesForList =
    workflowDef.key === 'lead_optimization' &&
    (requestedTab === 'results' || (!requestedTab && Boolean(requestedTaskRowId)));
  const shouldIncludeTaskProperties = workflowDef.key === 'lead_optimization' ? false : true;
  const shouldUseTaskListView = workflowDef.key === 'lead_optimization' || workflowDef.key === 'peptide_design';
  const taskRowsBase = sortProjectTasks(
    await (shouldUseTaskListView
      ? listProjectTasksForList(next.id, {
          includeComponents: shouldIncludeTaskComponents,
          includeConfidence: shouldIncludeTaskConfidence,
          includeProperties: shouldIncludeTaskProperties,
          includeLeadOptSummary: workflowDef.key === 'lead_optimization',
          includeLeadOptCandidates: shouldIncludeLeadOptCandidatesForList,
          taskRowIds: projectAccessScope === 'task_share' ? accessInfo.taskIds : undefined,
          accessScope: projectAccessScope,
          accessLevel: accessInfo.accessLevel || 'owner',
          editableTaskIds: accessInfo.editableTaskIds
        })
      : listProjectTasksCompact(next.id, {
          taskRowIds: projectAccessScope === 'task_share' ? accessInfo.taskIds : undefined,
          accessScope: projectAccessScope,
          accessLevel: accessInfo.accessLevel || 'owner',
          editableTaskIds: accessInfo.editableTaskIds
        }))
  );
  if (projectAccessScope === 'task_share' && requestedTaskRowId && !taskRowsBase.some((row) => row.id === requestedTaskRowId)) {
    throw new Error('You do not have permission to access this task.');
  }
  const accessibleProject =
    projectAccessScope === 'task_share'
      ? sanitizeProjectForTaskShare(
          {
            ...next,
            access_scope: projectAccessScope,
            access_level: accessInfo.accessLevel || 'viewer',
            accessible_task_ids: accessInfo.taskIds,
            editable_task_ids: accessInfo.editableTaskIds
          },
          taskRowsBase
        )
      : {
          ...next,
          access_scope: projectAccessScope,
          access_level: accessInfo.accessLevel || 'owner',
          accessible_task_ids: [],
          editable_task_ids: accessInfo.editableTaskIds
        };

  const {
    taskRows,
    activeTaskRow,
    requestedTaskRow,
    latestDraftTask,
    snapshotSourceTaskRow,
  } = await resolveTaskSnapshotContext({
    taskRowsBase,
    activeTaskId,
    locationSearch,
    requestNewTask,
    workflowKey: workflowDef.key,
    getProjectTaskById,
    sortProjectTasks,
  });

  const savedConfig = loadProjectInputConfig(accessibleProject.id);
  const baseConfig = requestNewTask ? defaultConfigFromProject(accessibleProject) : savedConfig || defaultConfigFromProject(accessibleProject);
  const taskAlignedConfig = mergeTaskSnapshotIntoConfig(baseConfig, snapshotSourceTaskRow);
  const backendConstraints = filterConstraintsByBackend(taskAlignedConfig.constraints, normalizedBackend);

  const savedUiState = loadProjectUiState(next.id);
  const loadedDraft: LoadedDraftFields = {
    taskName: String(snapshotSourceTaskRow?.name || '').trim(),
    taskSummary: String(snapshotSourceTaskRow?.summary || '').trim(),
    backend: normalizedBackend,
    use_msa: accessibleProject.use_msa,
    msa_mode: accessibleProject.msa_mode ?? (accessibleProject.use_msa ? 'uniref' : 'none'),
    color_mode: accessibleProject.color_mode === 'alphafold' ? 'alphafold' : 'default',
    inputConfig: {
      ...taskAlignedConfig,
      constraints: backendConstraints,
      options: enrichPeptideResiduePoolFromLibrary(
        taskAlignedConfig.options,
        savedUiState?.customResidueLibrary || []
      ),
    },
  };

  const {
    restoredTemplates: restoredTemplatesMeta,
    savedTaskTemplates,
    hydratedTaskAffinityUploads,
    restoredAffinityUploads,
  } = resolveRestoredEditorState({
    requestNewTask,
    loadedComponents: loadedDraft.inputConfig.components,
    savedUiState,
    requestedTaskRow,
    activeTaskRow,
    latestDraftTask,
    snapshotSourceTaskRow,
    resolveAffinityUploadStorageTaskRowId,
    readTaskProteinTemplates,
    hasProteinTemplates,
    readTaskAffinityUploads,
  });

  const templateOwnerTask = snapshotSourceTaskRow || requestedTaskRow || activeTaskRow || latestDraftTask;
  const restoredTemplates: Record<string, ProteinTemplateUpload> = { ...restoredTemplatesMeta };
  const needsContentHydration = Object.values(restoredTemplates).some(
    (template) => !String(template?.content || '').trim()
  );
  const ownerBackendTaskId = String(templateOwnerTask?.task_id || '').trim();
  const shouldFetchServerTemplates =
    Boolean(ownerBackendTaskId) &&
    (needsContentHydration ||
      (Object.keys(restoredTemplates).length === 0 &&
        loadedDraft.inputConfig.components.some((c) => c.type === 'protein') &&
        isPredictionLikeWorkflow));

  let templateFetchError: string | null = null;
  if (shouldFetchServerTemplates && ownerBackendTaskId) {
    try {
      const serverTemplates = await fetchTaskProteinTemplates(ownerBackendTaskId, accessibleProject.id);
      const validProteinIds = new Set(
        loadedDraft.inputConfig.components.filter((c) => c.type === 'protein').map((c) => c.id)
      );
      for (const [componentId, remote] of Object.entries(serverTemplates)) {
        if (!validProteinIds.has(componentId) || !remote.content.trim()) continue;
        const existing = restoredTemplates[componentId];
        const parsedChains =
          existing && Object.keys(existing.chainSequences || {}).length > 0
            ? existing.chainSequences
            : extractProteinChainSequences(remote.content, remote.format);
        const chainId = existing?.chainId || Object.keys(parsedChains)[0] || 'A';
        restoredTemplates[componentId] = {
          fileName: existing?.fileName || remote.fileName,
          format: existing?.format || remote.format,
          content: remote.content,
          chainId,
          chainSequences: parsedChains,
        };
      }
    } catch (err) {
      templateFetchError = err instanceof Error ? err.message : 'Failed to load task templates.';
    }
  }

  const stillMissingContent = Object.values(restoredTemplates).some(
    (template) => !String(template?.content || '').trim()
  );
  if (stillMissingContent) {
    const candidateScopes = [
      templateOwnerTask?.id || '',
      'draft',
    ].filter(Boolean);
    for (const scope of candidateScopes) {
      const blobs = await loadTemplateBlobs(accessibleProject.id, scope);
      for (const [componentId, template] of Object.entries(restoredTemplates)) {
        if (String(template.content || '').trim()) continue;
        const content = blobs[componentId];
        if (!content || !content.trim()) continue;
        const chainSequences =
          Object.keys(template.chainSequences || {}).length > 0
            ? template.chainSequences
            : extractProteinChainSequences(content, template.format);
        restoredTemplates[componentId] = {
          ...template,
          content,
          chainSequences,
        };
      }
    }
  }

  const hydratedTaskTemplates: Record<string, Record<string, ProteinTemplateUpload>> = { ...savedTaskTemplates };
  if (templateOwnerTask?.id && hasProteinTemplates(restoredTemplates)) {
    hydratedTaskTemplates[templateOwnerTask.id] = restoredTemplates;
  }

  const hasRestoredTargetTemplate = Object.values(restoredTemplates).some(
    (template) => String(template?.content || '').trim().length > 0
  );
  loadedDraft.inputConfig.options = pocketOptionsWithRestoredTemplate(
    loadedDraft.inputConfig.options,
    hasRestoredTargetTemplate
  );

  const defaultContextTask = snapshotSourceTaskRow || requestedTaskRow || activeTaskRow;
  const contextHasResult = Boolean(
    String(defaultContextTask?.structure_name || '').trim() ||
      hasRecordData(defaultContextTask?.confidence) ||
      hasRecordData(defaultContextTask?.affinity)
  );
  const projectHasResult = Boolean(
    String(accessibleProject.structure_name || '').trim() ||
      hasRecordData(accessibleProject.confidence) ||
      hasRecordData(accessibleProject.affinity)
  );

  const contextHasLeadOptResult = hasLeadOptResultPayload(defaultContextTask);
  const projectHasLeadOptResult = hasLeadOptResultPayload(accessibleProject);

  let suggestedWorkspaceTab: 'results' | 'components' | 'basics' | null = null;
  if (!query.get('tab')) {
    if (workflowDef.key === 'lead_optimization') {
      if (requestedTaskRowId) {
        suggestedWorkspaceTab = 'results';
      } else {
        suggestedWorkspaceTab =
          requestNewTask || (!contextHasLeadOptResult && !projectHasLeadOptResult)
            ? 'components'
            : 'results';
      }
    } else if (requestNewTask && (isPredictionLikeWorkflow || workflowDef.key === 'affinity')) {
      suggestedWorkspaceTab = 'components';
    } else if (isPredictionLikeWorkflow || workflowDef.key === 'affinity') {
      suggestedWorkspaceTab = contextHasResult || projectHasResult ? 'results' : 'components';
    } else {
      suggestedWorkspaceTab = 'basics';
    }
  }

  return {
    project: accessibleProject,
    projectTasks: taskRows,
    draft: loadedDraft,
    savedDraftFingerprint: createDraftFingerprint(loadedDraft),
    savedComputationFingerprint: createComputationFingerprint(loadedDraft),
    savedTemplateFingerprint: createProteinTemplatesFingerprint(restoredTemplates),
    savedAffinityUploadsFingerprint: createAffinityUploadsFingerprint(restoredAffinityUploads),
    proteinTemplates: restoredTemplates,
    customResidueLibrary: savedUiState?.customResidueLibrary || [],
    taskProteinTemplates: hydratedTaskTemplates,
    taskAffinityUploads: hydratedTaskAffinityUploads,
    loadWarning: templateFetchError,
    activeConstraintId: savedUiState?.activeConstraintId || null,
    selectedConstraintTemplateComponentId: savedUiState?.selectedConstraintTemplateComponentId || null,
    suggestedWorkspaceTab,
  };
}
