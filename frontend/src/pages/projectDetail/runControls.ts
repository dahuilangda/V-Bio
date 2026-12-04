import type { Dispatch, MutableRefObject, SetStateAction } from 'react';
import type { Project } from '../../types/models';

export type RunNoticeTone = 'info' | 'success' | 'warning';

export interface RunNotice {
  text: string;
  tone: RunNoticeTone;
}

export function queuedRunNotice(params: { taskId: string; hasPersistenceWarnings: boolean }): RunNotice {
  const taskLabel = `Task ${params.taskId.slice(0, 8)}`;
  if (params.hasPersistenceWarnings) {
    return { text: `${taskLabel} queued, but some task details could not be saved.`, tone: 'warning' };
  }
  return { text: `${taskLabel} queued.`, tone: 'success' };
}

export function showRunQueuedNotice(params: {
  notice: RunNotice;
  runNoticeTimerRef: MutableRefObject<number | null>;
  setRunNotice: Dispatch<SetStateAction<RunNotice | null>>;
}): void {
  const { notice, runNoticeTimerRef, setRunNotice } = params;
  if (runNoticeTimerRef.current !== null) {
    window.clearTimeout(runNoticeTimerRef.current);
    runNoticeTimerRef.current = null;
  }
  setRunNotice(notice);
  runNoticeTimerRef.current = window.setTimeout(() => {
    runNoticeTimerRef.current = null;
    setRunNotice(null);
  }, 4200);
}

export function handleRunAction(params: {
  runDisabled: boolean;
  submitTask: (notifyEmailOverride?: string) => Promise<void>;
  notifyEmailOverride?: string;
}): void {
  const { runDisabled, submitTask, notifyEmailOverride } = params;
  if (runDisabled) return;
  // submit re-throws for the Copilot chain and already surfaced the error via
  // setError; this .catch keeps the Run button path from an unhandled rejection
  void submitTask(notifyEmailOverride).catch(() => {});
}

export function handleRunCurrentDraft(params: {
  setRunMenuOpen: Dispatch<SetStateAction<boolean>>;
  submitTask: () => Promise<void>;
}): void {
  const { setRunMenuOpen, submitTask } = params;
  setRunMenuOpen(false);
  void submitTask().catch(() => {});
}

export function handleRestoreSavedDraft(params: {
  setRunMenuOpen: Dispatch<SetStateAction<boolean>>;
  loadProject: () => Promise<void>;
}): void {
  const { setRunMenuOpen, loadProject } = params;
  setRunMenuOpen(false);
  void loadProject();
}

export function handleResetFromHeader(params: {
  saving: boolean;
  submitting: boolean;
  loading: boolean;
  hasUnsavedChanges: boolean;
  onRestore: () => void;
}): void {
  const { saving, submitting, loading, hasUnsavedChanges, onRestore } = params;
  if (saving || submitting || loading || !hasUnsavedChanges) return;
  if (!window.confirm('Discard your unsaved changes?')) {
    return;
  }
  onRestore();
}

export async function submitTaskByWorkflow(params: {
  /** Dialog-confirmed email riding WITH this submit (beats the draft-write race). */
  notifyEmailOverride?: string;
  project: Project | null;
  draft: unknown;
  submitInFlightRef: MutableRefObject<boolean>;
  workflowKey: string;
  getWorkflowDefinition: (taskType: string) => { key: string; title: string };
  setError: Dispatch<SetStateAction<string | null>>;
  submitAffinityTask: (notifyEmailOverride?: string) => Promise<void>;
  submitPredictionTask: (notifyEmailOverride?: string) => Promise<void>;
}): Promise<void> {
  const {
    notifyEmailOverride,
    project,
    draft,
    submitInFlightRef,
    workflowKey,
    getWorkflowDefinition,
    setError,
    submitAffinityTask,
    submitPredictionTask,
  } = params;

  if (!project || !draft) return;
  if (submitInFlightRef.current) return;

  if (workflowKey === 'affinity') {
    await submitAffinityTask(notifyEmailOverride);
    return;
  }
  if (workflowKey === 'lead_optimization') {
    setError('Start lead optimization from the Build panel.');
    return;
  }

  const workflow = getWorkflowDefinition(project.task_type);
  if (workflow.key !== 'prediction' && workflow.key !== 'peptide_design' && workflow.key !== 'virtual_screening') {
    setError(`${workflow.title} can't be run from this page yet.`);
    return;
  }

  await submitPredictionTask(notifyEmailOverride);
}
