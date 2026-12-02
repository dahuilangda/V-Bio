import { describe, expect, it } from 'vitest';
import type { ProjectTask, ProteinTemplateUpload } from '../../types/models';
import { readTaskProteinTemplates } from './projectTaskSnapshot';
import { resolveRestoredEditorState } from './projectLoadHelpers';
import { hasProteinTemplates } from './projectDraftUtils';

function makeTask(id: string, templateUpload?: Record<string, unknown>): ProjectTask {
  return {
    id,
    project_id: 'proj-1',
    name: 'Task',
    summary: '',
    task_id: `backend-${id}`,
    task_state: 'SUCCESS',
    status_text: 'Done',
    error_text: '',
    backend: 'protenix',
    seed: 42,
    protein_sequence: 'ACDEF',
    ligand_smiles: '',
    components: [
      {
        id: 'prot-1',
        type: 'protein',
        numCopies: 1,
        sequence: 'ACDEF',
        ...(templateUpload ? { templateUpload } : {})
      } as unknown as ProjectTask['components'][number]
    ],
    constraints: [],
    properties: { affinity: false, target: null, ligand: null, binder: null },
    confidence: {},
    affinity: {},
    structure_name: 'model.cif',
    submitted_at: null,
    completed_at: null,
    duration_seconds: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z'
  };
}

describe('protein template restoration', () => {
  it('keeps template metadata from Postgres rows when content was stripped', () => {
    const task = makeTask('row-1', {
      fileName: '8HNH.pdb',
      format: 'pdb',
      chainId: 'A',
      chainSequences: { A: 'ACDEF' }
    });
    const templates = readTaskProteinTemplates(task);
    expect(templates['prot-1']).toEqual({
      fileName: '8HNH.pdb',
      format: 'pdb',
      content: '',
      chainId: 'A',
      chainSequences: { A: 'ACDEF' }
    });
  });

  it('does not leak project-level templates onto a completed task that had none', () => {
    const taskWithoutTemplate = makeTask('row-no-tpl');
    const cachedOther: Record<string, ProteinTemplateUpload> = {
      'prot-1': {
        fileName: 'other.pdb',
        format: 'pdb',
        content: 'ATOM 1',
        chainId: 'A',
        chainSequences: { A: 'ACDEF' }
      }
    };
    const resolved = resolveRestoredEditorState({
      requestNewTask: false,
      loadedComponents: taskWithoutTemplate.components,
      savedUiState: { proteinTemplates: cachedOther, taskProteinTemplates: {} },
      requestedTaskRow: taskWithoutTemplate,
      activeTaskRow: taskWithoutTemplate,
      latestDraftTask: null,
      snapshotSourceTaskRow: taskWithoutTemplate,
      resolveAffinityUploadStorageTaskRowId: () => null,
      readTaskProteinTemplates,
      hasProteinTemplates,
      readTaskAffinityUploads: () => ({ target: null, ligand: null })
    });
    expect(resolved.restoredTemplates).toEqual({});
  });
});
