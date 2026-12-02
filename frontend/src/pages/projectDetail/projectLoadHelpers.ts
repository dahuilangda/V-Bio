import type { AffinityPersistedUploads } from '../../hooks/useAffinityWorkflow';
import type { InputComponent, ProjectTask, ProteinTemplateUpload } from '../../types/models';

interface SavedUiStateLike {
  proteinTemplates?: Record<string, ProteinTemplateUpload>;
  taskProteinTemplates?: Record<string, Record<string, ProteinTemplateUpload>>;
  taskAffinityUploads?: Record<string, unknown>;
}

export function workspaceLoadSearchKey(locationSearch: string): string {
  const query = new URLSearchParams(locationSearch);
  for (const key of ['tab', 'task_row_id', 'task_list_page', 'clone_task_row_id']) query.delete(key);
  Array.from(query.keys())
    .filter((key) => key.startsWith('copilot_'))
    .forEach((key) => query.delete(key));
  const next = query.toString();
  return next ? `?${next}` : '';
}

export async function resolveTaskSnapshotContext(params: {
  taskRowsBase: ProjectTask[];
  activeTaskId: string;
  locationSearch: string;
  requestNewTask: boolean;
  workflowKey: string;
  getProjectTaskById: (
    taskRowId: string,
    options?: {
      includeComponents?: boolean;
      includeConstraints?: boolean;
      includeProperties?: boolean;
      includeLeadOptSummary?: boolean;
      includeLeadOptCandidates?: boolean;
      includeConfidence?: boolean;
      includeAffinity?: boolean;
      includeProteinSequence?: boolean;
    }
  ) => Promise<ProjectTask | null>;
  sortProjectTasks: (rows: ProjectTask[]) => ProjectTask[];
}): Promise<{
  taskRows: ProjectTask[];
  activeTaskRow: ProjectTask | null;
  requestedTaskRow: ProjectTask | null;
  latestDraftTask: ProjectTask | null;
  snapshotSourceTaskRow: ProjectTask | null;
}> {
  const { taskRowsBase, activeTaskId, locationSearch, requestNewTask, workflowKey, getProjectTaskById, sortProjectTasks } = params;
  const activeTaskRow =
    activeTaskId.length > 0
      ? taskRowsBase.find((item) => String(item.task_id || '').trim() === activeTaskId) || null
      : null;

  const query = new URLSearchParams(locationSearch);
  const requestedTaskRowId = query.get('task_row_id');
  const sourceTaskRowId = query.get('source_task_row_id');
  const requestedTab = String(query.get('tab') || '').trim().toLowerCase();
  const requestedTaskRow =
    requestedTaskRowId && requestedTaskRowId.trim()
      ? taskRowsBase.find((item) => String(item.id || '').trim() === requestedTaskRowId.trim()) || null
      : null;
  const sourceTaskRow =
    sourceTaskRowId && sourceTaskRowId.trim()
      ? taskRowsBase.find((item) => String(item.id || '').trim() === sourceTaskRowId.trim()) || null
      : null;

  const snapshotSourceTaskRowBase = requestNewTask ? sourceTaskRow || null : requestedTaskRow || activeTaskRow;
  const latestDraftTask = requestNewTask
    ? null
    : (() => {
        if (requestedTaskRow && requestedTaskRow.task_state === 'DRAFT' && !String(requestedTaskRow.task_id || '').trim()) {
          return requestedTaskRow;
        }
        return taskRowsBase.find((item) => item.task_state === 'DRAFT' && !String(item.task_id || '').trim()) || null;
      })();

  const snapshotTaskRowId = snapshotSourceTaskRowBase?.id || latestDraftTask?.id || null;
  const shouldLoadSnapshotDetail = Boolean(
    snapshotTaskRowId &&
      (
        workflowKey === 'prediction' ||
        workflowKey === 'peptide_design' ||
        workflowKey === 'affinity' ||
        workflowKey === 'lead_optimization'
      )
  );
  const snapshotSourceTaskRowDetail =
    shouldLoadSnapshotDetail && snapshotTaskRowId
      ? await (async () => {
          if (workflowKey !== 'lead_optimization') {
            return await getProjectTaskById(snapshotTaskRowId);
          }
          const loadForComponents =
            requestNewTask || requestedTab === 'components' || requestedTab === 'constraints';
          const loadForResults = !requestNewTask && (!requestedTab || requestedTab === 'results');
          if (loadForComponents) {
            return await getProjectTaskById(snapshotTaskRowId, {
              includeComponents: true,
              includeConstraints: true,
              includeProperties: true,
              includeConfidence: false,
              includeAffinity: false,
              includeProteinSequence: true
            });
          }
          return await getProjectTaskById(snapshotTaskRowId, {
            includeComponents: true,
            includeConstraints: false,
            includeProperties: false,
            includeLeadOptSummary: true,
            includeLeadOptCandidates: loadForResults,
            includeConfidence: true,
            includeAffinity: false,
            includeProteinSequence: false
          });
        })()
      : null;
  const snapshotSourceTaskRow = snapshotSourceTaskRowDetail || snapshotSourceTaskRowBase;

  const taskRows = sortProjectTasks(
    taskRowsBase.map((item) =>
      snapshotSourceTaskRowDetail && item.id === snapshotSourceTaskRowDetail.id ? snapshotSourceTaskRowDetail : item
    )
  );

  return {
    taskRows,
    activeTaskRow,
    requestedTaskRow,
    latestDraftTask,
    snapshotSourceTaskRow,
  };
}

export function resolveRestoredEditorState(params: {
  requestNewTask: boolean;
  loadedComponents: InputComponent[];
  savedUiState: SavedUiStateLike | null | undefined;
  requestedTaskRow: ProjectTask | null;
  activeTaskRow: ProjectTask | null;
  latestDraftTask: ProjectTask | null;
  snapshotSourceTaskRow: ProjectTask | null;
  resolveAffinityUploadStorageTaskRowId: (taskRowId: string | null | undefined) => string | null;
  readTaskProteinTemplates: (task: ProjectTask | null) => Record<string, ProteinTemplateUpload>;
  hasProteinTemplates: (templates: Record<string, ProteinTemplateUpload> | null | undefined) => boolean;
  readTaskAffinityUploads: (task: ProjectTask | null) => AffinityPersistedUploads;
}): {
  restoredTemplates: Record<string, ProteinTemplateUpload>;
  savedTaskTemplates: Record<string, Record<string, ProteinTemplateUpload>>;
  hydratedTaskAffinityUploads: Record<string, AffinityPersistedUploads>;
  restoredAffinityUploads: AffinityPersistedUploads;
} {
  const {
    requestNewTask,
    loadedComponents,
    savedUiState,
    requestedTaskRow,
    activeTaskRow,
    latestDraftTask,
    snapshotSourceTaskRow,
    resolveAffinityUploadStorageTaskRowId,
    readTaskProteinTemplates,
    hasProteinTemplates,
    readTaskAffinityUploads,
  } = params;

  const validProteinIds = new Set(
    loadedComponents.filter((component) => component.type === 'protein').map((component) => component.id)
  );

  const savedTaskTemplates = savedUiState?.taskProteinTemplates || {};
  const savedProjectTemplates = savedUiState?.proteinTemplates || {};
  const readSavedTaskTemplates = (task: ProjectTask | null) => {
    if (!task) return {};
    return savedTaskTemplates[task.id] || {};
  };

  const mergeTaskTemplates = (
    embedded: Record<string, ProteinTemplateUpload>,
    cached: Record<string, ProteinTemplateUpload>
  ): Record<string, ProteinTemplateUpload> => {
    if (!hasProteinTemplates(embedded)) return cached;
    if (!hasProteinTemplates(cached)) return embedded;
    const merged: Record<string, ProteinTemplateUpload> = {};
    for (const [componentId, meta] of Object.entries(embedded)) {
      const local = cached[componentId];
      merged[componentId] = {
        ...meta,
        content: meta.content || local?.content || '',
        chainSequences:
          Object.keys(meta.chainSequences || {}).length > 0
            ? meta.chainSequences
            : local?.chainSequences || {}
      };
    }
    return merged;
  };

  const templateSource = (() => {
    const projectScopedTemplates = hasProteinTemplates(savedProjectTemplates) ? savedProjectTemplates : {};
    if (requestNewTask) {
      if (snapshotSourceTaskRow) {
        const merged = mergeTaskTemplates(
          readTaskProteinTemplates(snapshotSourceTaskRow),
          readSavedTaskTemplates(snapshotSourceTaskRow)
        );
        if (hasProteinTemplates(merged)) return merged;
      }
      return projectScopedTemplates;
    }
    const targetTask = requestedTaskRow || activeTaskRow || latestDraftTask;
    if (targetTask) {
      const merged = mergeTaskTemplates(
        readTaskProteinTemplates(targetTask),
        readSavedTaskTemplates(targetTask)
      );
      if (hasProteinTemplates(merged)) return merged;
      return {};
    }
    return projectScopedTemplates;
  })();

  const restoredTemplates = Object.fromEntries(
    Object.entries(templateSource).filter(([componentId]) => validProteinIds.has(componentId))
  ) as Record<string, ProteinTemplateUpload>;

  const restoredTaskAffinityUploadsRaw = savedUiState?.taskAffinityUploads || {};
  const restoredTaskAffinityUploads: Record<string, AffinityPersistedUploads> = {};
  for (const [scopeKey, uploads] of Object.entries(restoredTaskAffinityUploadsRaw as Record<string, unknown>)) {
    if (scopeKey === '__legacy__') {
      restoredTaskAffinityUploads.__legacy__ = uploads as AffinityPersistedUploads;
      continue;
    }
    const storageTaskRowId = resolveAffinityUploadStorageTaskRowId(scopeKey);
    if (!storageTaskRowId) continue;
    restoredTaskAffinityUploads[storageTaskRowId] = uploads as AffinityPersistedUploads;
  }

  const affinityContextTaskRowId =
    snapshotSourceTaskRow?.id || requestedTaskRow?.id || activeTaskRow?.id || latestDraftTask?.id || null;
  const restoredAffinityUploadsFromLegacyScope = restoredTaskAffinityUploads.__legacy__ || null;
  const restoredAffinityUploadsFromTask = readTaskAffinityUploads(snapshotSourceTaskRow);
  const restoredAffinityUploadsFromTaskScope = affinityContextTaskRowId
    ? restoredTaskAffinityUploads[affinityContextTaskRowId] || null
    : null;

  const restoredAffinityUploads: AffinityPersistedUploads = {
    target:
      restoredAffinityUploadsFromTaskScope?.target ||
      restoredAffinityUploadsFromTask.target ||
      (!affinityContextTaskRowId ? restoredAffinityUploadsFromLegacyScope?.target : null),
    ligand:
      restoredAffinityUploadsFromTaskScope?.ligand ||
      restoredAffinityUploadsFromTask.ligand ||
      (!affinityContextTaskRowId ? restoredAffinityUploadsFromLegacyScope?.ligand : null),
  };

  const hydratedTaskAffinityUploads = { ...restoredTaskAffinityUploads };
  if (affinityContextTaskRowId && (restoredAffinityUploads.target || restoredAffinityUploads.ligand)) {
    hydratedTaskAffinityUploads[affinityContextTaskRowId] = restoredAffinityUploads;
  }

  return {
    restoredTemplates,
    savedTaskTemplates,
    hydratedTaskAffinityUploads,
    restoredAffinityUploads,
  };
}
