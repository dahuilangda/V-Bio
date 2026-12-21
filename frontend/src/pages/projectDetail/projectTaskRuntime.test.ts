import { describe, expect, it, vi, beforeEach } from 'vitest';
import type { Project, ProjectTask } from '../../types/models';
import { pullResultForViewerTask, refreshTaskStatus } from './projectTaskRuntime';

vi.mock('../../api/backendApi', () => ({
  downloadResultBlob: vi.fn(),
  getTaskStatus: vi.fn()
}));

vi.mock('../../api/backendResultParserApi', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/backendResultParserApi')>(),
  parseResultBundle: vi.fn()
}));

import { parseResultBundle } from '../../api/backendResultParserApi';
import { downloadResultBlob, getTaskStatus } from '../../api/backendApi';

const getTaskStatusMock = vi.mocked(getTaskStatus);
const DONE_AT = '2026-11-24T23:15:31.658158+00:00';

function makeProject(taskState: string, taskId = 'tid-1'): Project {
  return {
    id: 'proj-1',
    name: 'P',
    task_type: 'peptide_design',
    task_id: taskId,
    task_state: taskState,
    status_text: '',
    error_text: '',
    confidence: {},
    affinity: {}
  } as unknown as Project;
}

function makeTaskRow(taskState: string, overrides: Partial<ProjectTask> = {}): ProjectTask {
  return {
    id: 'row-1',
    project_id: 'proj-1',
    task_id: 'tid-1',
    task_state: taskState,
    status_text: '',
    error_text: '',
    properties: {},
    confidence: {},
    affinity: {},
    ...overrides
  } as unknown as ProjectTask;
}

function makeParams(project: Project, tasks: ProjectTask[]) {
  const setProject = vi.fn((updater: (prev: Project | null) => Project | null) => updater(project));
  const setProjectTasks = vi.fn((updater: (prev: ProjectTask[]) => ProjectTask[]) => updater(tasks));
  return {
    project,
    projectTasks: tasks,
    statusRefreshInFlightRef: { current: new Set<string>() },
    setError: vi.fn(),
    setStatusInfo: vi.fn(),
    setProject,
    setProjectTasks,
    sortProjectTasks: (rows: ProjectTask[]) => rows,
    patch: vi.fn(async () => project),
    patchTask: vi.fn(async (_taskRowId: string, _payload: Partial<ProjectTask>) => makeTaskRow('SUCCESS')),
    pullResultForViewer: vi.fn(async () => undefined),
    options: {}
  };
}

beforeEach(() => {
  getTaskStatusMock.mockReset();
});

describe('refreshTaskStatus DB write policy', () => {
  it('does not PATCH the DB for progress-only changes while RUNNING', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'RUNNING',
      info: { progress: { status_message: 'Generation 3', elapsed_seconds: 91 } }
    } as never);
    const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

    await refreshTaskStatus(params as never);

    expect(params.patch).not.toHaveBeenCalled();
    expect(params.patchTask).not.toHaveBeenCalled();
    expect(params.pullResultForViewer).not.toHaveBeenCalled();
    expect(params.setProjectTasks).toHaveBeenCalled();
    expect(params.setProject).toHaveBeenCalled();
  });

  it('does not touch state at all when nothing changed between polls', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'RUNNING',
      info: { status: 'Generation 3' }
    } as never);
    const row = makeTaskRow('RUNNING', { status_text: 'Generation 3' });
    const project = makeProject('RUNNING');
    project.status_text = 'Generation 3';
    const params = makeParams(project, [row]);

    const changed = await refreshTaskStatus(params as never);

    expect(changed).toBe(false);
    expect(params.setProjectTasks).not.toHaveBeenCalled();
    expect(params.setProject).not.toHaveBeenCalled();
  });

  it('writes the DB once on a RUNNING→SUCCESS transition and pulls the result', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'SUCCESS',
      info: { progress: { status_message: 'done' }, completed_at: DONE_AT }
    } as never);
    const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

    await refreshTaskStatus(params as never);

    expect(params.patch).toHaveBeenCalledTimes(1);
    expect(params.patchTask).toHaveBeenCalledTimes(1);
    const taskPatch = params.patchTask.mock.calls[0][1] as Partial<ProjectTask>;
    expect(taskPatch.task_state).toBe('SUCCESS');
    expect(taskPatch.completed_at).toBe(DONE_AT);
    expect(taskPatch.confidence).toBeUndefined();
    expect(params.pullResultForViewer).toHaveBeenCalledTimes(1);
  });

  it('takes the completion time from the runtime on a RUNNING→FAILURE transition', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'FAILURE',
      info: { exc_message: 'Engine failed', completed_at: DONE_AT }
    } as never);
    const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

    await refreshTaskStatus(params as never);

    const taskPatch = params.patchTask.mock.calls[0][1] as Partial<ProjectTask>;
    expect(taskPatch.task_state).toBe('FAILURE');
    expect(taskPatch.completed_at).toBe(DONE_AT);
  });

  it('does not PATCH a terminal row when no completion time was recorded', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'FAILURE',
      info: { exc_message: 'Engine failed' }
    } as never);
    const params = makeParams(makeProject('FAILURE'), [makeTaskRow('FAILURE')]);

    await refreshTaskStatus(params as never);

    expect(params.patch).not.toHaveBeenCalled();
    expect(params.patchTask).not.toHaveBeenCalled();
  });

  it('strips bulk structure text from runtime peptide candidate rows', async () => {
    getTaskStatusMock.mockResolvedValue({
      task_id: 'tid-1',
      state: 'RUNNING',
      info: {
        peptide_design: {
          best_sequences: [
            {
              peptide_sequence: 'ACDE',
              generation: 1,
              rank: 1,
              structure_text: 'data _atom_site.xyz\n' + 'x'.repeat(5000)
            }
          ]
        }
      }
    } as never);
    const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

    await refreshTaskStatus(params as never);

    const updater = params.setProjectTasks.mock.calls[0][0] as (prev: ProjectTask[]) => ProjectTask[];
    const nextRows = updater([makeTaskRow('RUNNING')]);
    const confidence = nextRows[0].confidence as Record<string, unknown>;
    const peptideDesign = confidence.peptide_design as Record<string, unknown>;
    const rows = peptideDesign.best_sequences as Array<Record<string, unknown>>;
    expect(rows).toHaveLength(1);
    expect(rows[0].structure_text).toBeUndefined();
    expect(rows[0].peptide_sequence).toBe('ACDE');
  });

  describe('change signal for the adaptive poll cadence', () => {
    it('reports no change when a RUNNING poll returns the same status', async () => {
      getTaskStatusMock.mockResolvedValue({
        task_id: 'tid-1',
        state: 'RUNNING',
        info: { status: 'Generation 3' }
      } as never);
      const row = makeTaskRow('RUNNING', { status_text: 'Generation 3' });
      const project = makeProject('RUNNING');
      project.status_text = 'Generation 3';
      const params = makeParams(project, [row]);

      const changed = await refreshTaskStatus(params as never);

      expect(changed).toBe(false);
    });

    it('reports a change when progress text moves while RUNNING', async () => {
      getTaskStatusMock.mockResolvedValue({
        task_id: 'tid-1',
        state: 'RUNNING',
        info: { status: 'Generation 4' }
      } as never);
      const row = makeTaskRow('RUNNING', { status_text: 'Generation 3' });
      const project = makeProject('RUNNING');
      project.status_text = 'Generation 3';
      const params = makeParams(project, [row]);

      const changed = await refreshTaskStatus(params as never);

      expect(changed).toBe(true);
    });

    it('reports a change on a RUNNING→SUCCESS transition', async () => {
      getTaskStatusMock.mockResolvedValue({
        task_id: 'tid-1',
        state: 'SUCCESS',
        info: { status: 'done' }
      } as never);
      const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

      const changed = await refreshTaskStatus(params as never);

      expect(changed).toBe(true);
    });

    it('reports no change when the status fetch fails', async () => {
      getTaskStatusMock.mockRejectedValue(new Error('backend down'));
      const params = makeParams(makeProject('RUNNING'), [makeTaskRow('RUNNING')]);

      const changed = await refreshTaskStatus(params as never);

      expect(changed).toBe(false);
    });
  });
});

it('keeps PAE with the loaded structure and out of persisted confidence', async () => {
  const pae_matrix = [[0, 3], [2, 0]];
  const pae_chain_bounds = [{ chain: 0, start: 0, end: 1 }];
  const setViewerResult = vi.fn();
  const patch = vi.fn(async (_payload: Partial<Project>) => null);
  vi.mocked(downloadResultBlob).mockResolvedValue(new Blob());
  vi.mocked(parseResultBundle).mockResolvedValue({
    structureText: 'data_sample',
    structureFormat: 'cif',
    structureName: 'sample.cif',
    confidence: { plddt: 90, pae_matrix, pae_chain_bounds },
    affinity: {}
  });

  await pullResultForViewerTask({
    taskId: 'sample', patch, patchTask: vi.fn(), setViewerResult, setResultError: vi.fn()
  });

  expect(setViewerResult).toHaveBeenCalledWith({
    taskId: 'sample', structureText: 'data_sample', structureFormat: 'cif', pae_matrix, pae_chain_bounds
  });
  const stored = patch.mock.calls[0][0].confidence;
  expect(stored).not.toHaveProperty('pae_matrix');
  expect(stored).not.toHaveProperty('pae_chain_bounds');
});
