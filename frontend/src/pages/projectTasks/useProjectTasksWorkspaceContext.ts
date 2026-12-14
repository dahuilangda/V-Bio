import { useMemo, useRef } from 'react';
import type { Project, ProjectTask } from '../../types/models';
import { loadProjectInputConfig } from '../../utils/projectInputs';
import { readPeptidePreviewFromProperties } from '../../utils/peptideTaskPreview';
import { canEditTask } from '../../utils/accessControl';
import { getWorkflowDefinition } from '../../utils/workflows';
import { isDraftTaskSnapshot } from '../projectDetail/projectTaskSnapshot';
import type { TaskListRow, TaskWorkflowFilter, WorkspacePairPreference } from './taskListTypes';
import { readVirtualScreeningRuntimeSignature, readVirtualScreeningTaskRowSummary } from './taskDataVirtualScreening';
import { resolveTaskWorkflowKey } from './taskPresentation';
import {
  alignConfidenceSeriesToLength,
  isProjectTaskRow,
  isSequenceLigandType,
  mean,
  readPeptideBestCandidatePreview,
  readPeptideTaskSummary,
  readLeadOptTaskSummary,
  readTaskConfidenceMetrics,
  readTaskLigandAtomPlddts,
  readTaskLigandRenderSmiles,
  readTaskLigandResiduePlddts,
  resolveTaskBackendValue,
  resolveTaskSelectionContext,
  sanitizeTaskRows
} from './taskDataUtils';

interface UseProjectTasksWorkspaceContextInput {
  project: Project | null;
  tasks: ProjectTask[];
}

interface UseProjectTasksWorkspaceContextResult {
  taskCountText: string;
  currentTaskRow: ProjectTask | null;
  backToCurrentTaskHref: string;
  createTaskHref: string;
  workspacePairPreference: WorkspacePairPreference;
  taskRows: TaskListRow[];
  workflowOptions: TaskWorkflowFilter[];
  backendOptions: string[];
}

function readTaskRowRuntimeCacheSignature(task: ProjectTask): string {
  const confidence =
    task.confidence && typeof task.confidence === 'object' && !Array.isArray(task.confidence)
      ? (task.confidence as Record<string, unknown>)
      : {};
  const peptideDesign =
    confidence.peptide_design && typeof confidence.peptide_design === 'object' && !Array.isArray(confidence.peptide_design)
      ? (confidence.peptide_design as Record<string, unknown>)
      : {};
  const peptideProgress =
    peptideDesign.progress && typeof peptideDesign.progress === 'object' && !Array.isArray(peptideDesign.progress)
      ? (peptideDesign.progress as Record<string, unknown>)
      : {};
  const topProgress =
    confidence.progress && typeof confidence.progress === 'object' && !Array.isArray(confidence.progress)
      ? (confidence.progress as Record<string, unknown>)
      : {};
  const peptidePreview = readPeptidePreviewFromProperties(task.properties) || {};

  return JSON.stringify({
    taskState: task.task_state,
    statusText: task.status_text,
    errorText: task.error_text,
    completedAt: task.completed_at,
    durationSeconds: task.duration_seconds,
    structureName: task.structure_name,
    confidencePlddt: confidence.plddt,
    confidenceIptm: confidence.iptm,
    confidencePae: confidence.pae,
    peptideDesign,
    peptideProgress,
    topProgress,
    peptidePreview,
    virtualScreeningPredictions: readVirtualScreeningRuntimeSignature(task)
  });
}

const TASK_MODE_KEYS: Record<string, readonly [option: string, summary: string]> = {
  affinity: ['affinityMode', 'affinity_mode_summary'],
  prediction: ['msaMode', 'msa_mode_summary']
};

function readTaskModeValue(task: ProjectTask, workflowKey: string): string {
  const [option, summary] = TASK_MODE_KEYS[workflowKey] || [];
  if (!option) return '';
  const properties =
    task.properties && typeof task.properties === 'object' && !Array.isArray(task.properties)
      ? (task.properties as unknown as Record<string, unknown>)
      : {};
  const inputOptions = properties.__vbio_input_options_v1;
  const options =
    inputOptions && typeof inputOptions === 'object' && !Array.isArray(inputOptions)
      ? (inputOptions as Record<string, unknown>)
      : {};
  const raw = String(options[option] || properties[summary] || '').trim().toLowerCase();
  if (workflowKey === 'prediction') return raw;
  if (raw === 'pose' || raw === 'refine' || raw === 'interface' || raw === 'dock') return raw;
  return raw === 'score' ? 'score' : '';
}

export function useProjectTasksWorkspaceContext({
  project,
  tasks
}: UseProjectTasksWorkspaceContextInput): UseProjectTasksWorkspaceContextResult {
  const taskRowCacheRef = useRef<
    Map<
      string,
      {
        taskRef: ProjectTask;
        cacheKey: string;
        row: TaskListRow;
      }
    >
  >(new Map());
  const taskCountText = useMemo(() => `${sanitizeTaskRows(tasks).length} tasks`, [tasks]);

  const currentTaskRow = useMemo(() => {
    if (!project) return null;
    const currentRuntimeTaskId = String(project.task_id || '').trim();
    if (currentRuntimeTaskId) {
      const matchedRuntime = tasks.find(
        (row) => isProjectTaskRow(row) && String(row.task_id || '').trim() === currentRuntimeTaskId
      );
      if (matchedRuntime) return matchedRuntime;
    }
    const latestDraft = tasks.find(
      (row) => isProjectTaskRow(row) && row.task_state === 'DRAFT' && !String(row.task_id || '').trim()
    );
    if (latestDraft) return latestDraft;
    return tasks.find((row) => isProjectTaskRow(row)) || null;
  }, [project, tasks]);

  const backToCurrentTaskHref = useMemo(() => {
    if (!project) return '/projects';
    const params = new URLSearchParams();
    const currentTaskId = String(currentTaskRow?.task_id || project.task_id || '').trim();
    params.set('tab', currentTaskId ? 'results' : 'components');
    if (currentTaskRow?.id) {
      params.set('task_row_id', currentTaskRow.id);
    }
    return `/projects/${project.id}?${params.toString()}`;
  }, [project, currentTaskRow]);

  const createTaskSourceRowId = useMemo(() => {
    const sanitizedTasks = sanitizeTaskRows(tasks);
    const preferredCurrentRow =
      currentTaskRow && canEditTask(currentTaskRow) && !isDraftTaskSnapshot(currentTaskRow)
        ? currentTaskRow
        : null;
    if (preferredCurrentRow?.id) return preferredCurrentRow.id;
    return (
      sanitizedTasks.find((row) => canEditTask(row) && !isDraftTaskSnapshot(row))?.id ||
      ''
    );
  }, [currentTaskRow, tasks]);

  const createTaskHref = useMemo(() => {
    if (!project) return '/projects';
    const params = new URLSearchParams();
    params.set('tab', 'components');
    params.set('new_task', '1');
    if (createTaskSourceRowId) {
      params.set('source_task_row_id', createTaskSourceRowId);
    }
    return `/projects/${project.id}?${params.toString()}`;
  }, [project, createTaskSourceRowId]);

  const workspacePairPreference = useMemo<WorkspacePairPreference>(() => {
    if (!project) {
      return {
        targetChainId: null,
        ligandChainId: null
      };
    }

    const savedConfig = loadProjectInputConfig(project.id);
    const savedTarget = String(savedConfig?.properties?.target || '')
      .trim();
    const savedLigand = String(savedConfig?.properties?.binder || savedConfig?.properties?.ligand || '')
      .trim();
    const currentProps =
      currentTaskRow?.properties && typeof currentTaskRow.properties === 'object' ? currentTaskRow.properties : null;
    const currentTarget = String(currentProps?.target || '')
      .trim();
    const currentLigand = String(currentProps?.binder || currentProps?.ligand || '')
      .trim();

    return {
      targetChainId: currentTarget || savedTarget || null,
      ligandChainId: currentLigand || savedLigand || null
    };
  }, [project, currentTaskRow]);

  const taskRows = useMemo<TaskListRow[]>(() => {
    const baseCacheKey = [
      String(project?.backend || '').trim(),
      String(project?.task_type || '').trim(),
      String(workspacePairPreference.targetChainId || '').trim(),
      String(workspacePairPreference.ligandChainId || '').trim()
    ].join('|');
    const nextCache = new Map<
      string,
      {
        taskRef: ProjectTask;
        cacheKey: string;
        row: TaskListRow;
      }
    >();
    const rows = sanitizeTaskRows(tasks).map((task) => {
      const taskRowId = String(task.id || '').trim();
      const cached = taskRowCacheRef.current.get(taskRowId);
      if (cached && cached.taskRef === task && cached.cacheKey.startsWith(baseCacheKey)) {
        nextCache.set(taskRowId, cached);
        return cached.row;
      }
      const cacheKey = baseCacheKey + '|' + readTaskRowRuntimeCacheSignature(task);

      const submittedTs = new Date(task.submitted_at || task.created_at).getTime();
      const resolvedWorkflow = resolveTaskWorkflowKey(task, project?.task_type || '');
      const workflowKey =
        resolvedWorkflow === 'affinity' ||
        resolvedWorkflow === 'lead_optimization' ||
        resolvedWorkflow === 'peptide_design' ||
        resolvedWorkflow === 'virtual_screening'
          ? resolvedWorkflow
          : 'prediction';
      const virtualScreening = workflowKey === 'virtual_screening'
        ? readVirtualScreeningTaskRowSummary(task)
        : null;
      const selection = resolveTaskSelectionContext(task, workspacePairPreference, workflowKey);
      const ligandAtomPlddts =
        virtualScreening?.ligandRenderAtomPlddts ??
        readTaskLigandAtomPlddts(task, selection.ligandChainId, selection.ligandComponentCount <= 1);
      const ligandRenderSmiles =
        virtualScreening?.ligandRenderSmiles ||
        (workflowKey === 'peptide_design'
          ? ''
          : workflowKey === 'prediction' || workflowKey === 'affinity'
            ? readTaskLigandRenderSmiles(task, selection.ligandChainId) || selection.ligandSmiles
            : selection.ligandSmiles);
      const peptideBest = workflowKey === 'peptide_design' ? readPeptideBestCandidatePreview(task) : null;
      const resolvedLigandSequence =
        workflowKey === 'peptide_design' && peptideBest?.sequence
          ? peptideBest.sequence
          : selection.ligandSequence;
      const resolvedLigandSequenceType =
        workflowKey === 'peptide_design' && peptideBest?.sequence
          ? 'protein'
          : selection.ligandSequenceType;
      const resolvedLigandSequenceModifications =
        workflowKey === 'peptide_design' && peptideBest?.sequence
          ? peptideBest.modifications
          : selection.ligandSequenceModifications;
      const ligandResiduePlddtsRaw =
        workflowKey === 'peptide_design' && peptideBest?.sequence
          ? peptideBest.residuePlddts ?? readTaskLigandResiduePlddts(task, peptideBest.binderChainId || selection.ligandChainId)
          : selection.ligandSequence && isSequenceLigandType(selection.ligandSequenceType)
            ? readTaskLigandResiduePlddts(task, selection.ligandChainId)
            : null;
      const ligandResiduePlddts = alignConfidenceSeriesToLength(ligandResiduePlddtsRaw, resolvedLigandSequence.length, null);
      const metricSelection =
        workflowKey === 'peptide_design' && peptideBest?.binderChainId
          ? { ...selection, ligandChainId: peptideBest.binderChainId }
          : selection;
      const metrics = virtualScreening?.metrics ??
        readTaskConfidenceMetrics(task, { ...metricSelection, strictPairIptm: true });
      const ligandMeanPlddt = mean(ligandAtomPlddts);
      const ligandSequenceMeanPlddt = mean(ligandResiduePlddts);
      const plddt =
        metrics.plddt !== null
          ? metrics.plddt
          : workflowKey === 'peptide_design'
            ? peptideBest?.plddt ?? ligandMeanPlddt ?? ligandSequenceMeanPlddt
            : ligandMeanPlddt ?? ligandSequenceMeanPlddt;
      const iptm = metrics.iptm !== null ? metrics.iptm : workflowKey === 'peptide_design' ? peptideBest?.iptm ?? null : null;
      const interfaceMetricValue =
        metrics.interfaceMetricValue !== null ? metrics.interfaceMetricValue : workflowKey === 'peptide_design' ? peptideBest?.iptm ?? null : null;
      const leadOpt = readLeadOptTaskSummary(task);
      const peptide = workflowKey === 'peptide_design' ? readPeptideTaskSummary(task) : null;
      const resolvedBucketCount =
        workflowKey === 'lead_optimization' && leadOpt
          ? leadOpt.bucketCount
          : null;
      const row: TaskListRow = {
        task,
        metrics: {
          ...metrics,
          plddt,
          iptm,
          interfaceMetricValue,
          interfaceMetricLabel: metrics.interfaceMetricSource === 'none' && interfaceMetricValue !== null ? 'ipTM' : metrics.interfaceMetricLabel,
          interfaceMetricSource: metrics.interfaceMetricSource === 'none' && interfaceMetricValue !== null ? 'iptm' : metrics.interfaceMetricSource
        },
        submittedTs,
        backendValue: resolveTaskBackendValue(task, project?.backend || ''),
        modeValue: virtualScreening?.modeValue || readTaskModeValue(task, workflowKey),
        ligandSmiles:
          virtualScreening?.ligandSmiles ||
          (workflowKey === 'peptide_design' ? '' : selection.ligandSmiles),
        ligandRenderSmiles,
        ligandIsSmiles: virtualScreening
          ? Boolean(virtualScreening.ligandSmiles)
          : workflowKey === 'peptide_design' ? false : selection.ligandIsSmiles,
        ligandAtomPlddts,
        ligandRenderAtomPlddts: ligandAtomPlddts,
        ligandSequence: resolvedLigandSequence,
        ligandSequenceType: resolvedLigandSequenceType,
        ligandSequenceModifications: resolvedLigandSequenceModifications,
        ligandResiduePlddts,
        workflowKey,
        workflowLabel: getWorkflowDefinition(workflowKey).shortTitle,
        leadOptMmpSummary: leadOpt?.summary || '',
        leadOptMmpStage: leadOpt?.stage || '',
        leadOptDatabaseId: leadOpt?.databaseId || '',
        leadOptDatabaseLabel: leadOpt?.databaseLabel || '',
        leadOptDatabaseSchema: leadOpt?.databaseSchema || '',
        leadOptTransformCount: leadOpt?.transformCount ?? null,
        leadOptCandidateCount: leadOpt?.candidateCount ?? null,
        leadOptBucketCount: resolvedBucketCount,
        leadOptPredictionTotal: leadOpt?.predictionTotal ?? null,
        leadOptPredictionQueued: leadOpt?.predictionQueued ?? null,
        leadOptPredictionRunning: leadOpt?.predictionRunning ?? null,
        leadOptPredictionSuccess: leadOpt?.predictionSuccess ?? null,
        leadOptPredictionFailure: leadOpt?.predictionFailure ?? null,
        leadOptSelectedFragmentIds: leadOpt?.selectedFragmentIds || [],
        leadOptSelectedAtomIndices: leadOpt?.selectedAtomIndices || [],
        leadOptSelectedFragmentQuery: leadOpt?.selectedFragmentQuery || '',
        peptideDesignMode: peptide?.designMode ?? null,
        peptideBinderLength: peptide?.binderLength ?? null,
        peptideIterations: peptide?.iterations ?? null,
        peptidePopulationSize: peptide?.populationSize ?? null,
        peptideEliteSize: peptide?.eliteSize ?? null,
        peptideCurrentGeneration: peptide?.currentGeneration ?? null,
        peptideTotalGenerations: peptide?.totalGenerations ?? null,
        peptideBestScore: peptide?.bestScore ?? null,
        peptideCandidateCount: peptide?.candidateCount ?? null,
        peptideCompletedTasks: peptide?.completedTasks ?? null,
        peptidePendingTasks: peptide?.pendingTasks ?? null,
        peptideTotalTasks: peptide?.totalTasks ?? null,
        peptideStage: peptide?.stage || '',
        peptideStatusMessage: peptide?.statusMessage || ''
      };
      nextCache.set(taskRowId, {
        taskRef: task,
        cacheKey,
        row
      });
      return row;
    });
    taskRowCacheRef.current = nextCache;
    return rows;
  }, [tasks, workspacePairPreference, project?.backend, project?.task_type]);

  const workflowOptions = useMemo<TaskWorkflowFilter[]>(
    () => Array.from(new Set(taskRows.map((row) => row.workflowKey))).sort((a, b) => a.localeCompare(b)),
    [taskRows]
  );

  const backendOptions = useMemo(
    () =>
      Array.from(new Set(taskRows.map((row) => row.backendValue).filter(Boolean))).sort((a, b) =>
        a.localeCompare(b)
      ),
    [taskRows]
  );

  return {
    taskCountText,
    currentTaskRow,
    backToCurrentTaskHref,
    createTaskHref,
    workspacePairPreference,
    taskRows,
    workflowOptions,
    backendOptions
  };
}
