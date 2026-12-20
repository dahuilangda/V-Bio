import { expect, it, vi } from 'vitest';
import { showCompleteModifiedPeptides } from '../modifiedPeptides';
import { applyStructureAppearancePipeline } from './structureAppearancePipeline';

vi.mock('../modifiedPeptides', () => ({ showCompleteModifiedPeptides: vi.fn() }));
vi.mock('../theme', () => ({
  waitForStructureEntries: async () => [],
  tryApplyAlphaFoldTheme: vi.fn(),
  tryApplyLeadOptResultsInteractionTheme: vi.fn(),
  tryApplyLeadOptSceneStyle: vi.fn()
}));

it.each(['default', 'alphafold'])('includes complete modified peptides in %s results', async (colorMode) => {
  const viewer = {};
  await applyStructureAppearancePipeline({
    viewer,
    colorMode,
    scenePreset: 'lead_opt',
    leadOptStyleVariant: 'results',
    suppressAutoFocus: false,
    autoFocusLigand: false,
    focusLigandAnchor: () => false,
    isRequestCurrent: () => true
  });
  expect(showCompleteModifiedPeptides).toHaveBeenCalledWith(viewer);
});
