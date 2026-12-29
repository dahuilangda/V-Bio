import { describe, expect, it, vi } from 'vitest';
import { renderToString } from 'react-dom/server';
import { WorkflowRuntimeSettingsSection } from './WorkflowRuntimeSettingsSection';

vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ session: { userId: 'u-1' } }) }));

type Props = Parameters<typeof WorkflowRuntimeSettingsSection>[0];
const noop = () => {};

function settings(overrides: Partial<Props> = {}): string {
  const props: Props = {
    isVisible: true,
    isEditable: true,
    isPredictionWorkflow: false,
    isPeptideDesignWorkflow: true,
    isDockingEngineAvailable: true,
    isAffinityWorkflow: false,
    backend: 'protenix2dock',
    seed: 42,
    isLowVram: false,
    peptideDesignMode: 'cyclic',
    peptideChirality: 'l',
    peptideDockingMode: 'fixed',
    peptideStructureMode: 'auto',
    peptideBinderLength: 12,
    peptideLengthMin: 6,
    peptideLengthMax: 12,
    isPeptideUseInitialSequence: false,
    peptideInitialSequence: '',
    peptideStructureUpload: null,
    onPeptideStructureUploadChange: noop,
    peptideSequenceMask: 'XXXXXXXXXXXX',
    onPeptideFixedModificationsChange: noop,
    peptideExcludedAAs: [],
    onPeptideExcludedAAsChange: noop,
    peptideIterations: 12,
    peptidePopulationSize: 16,
    peptideEliteSize: 5,
    peptideResiduePool: [],
    peptideNonNaturalMin: 0,
    peptideNonNaturalMax: 0,
    peptideCustomResidueLibrary: [],
    onCustomResidueLibraryChange: noop,
    peptideBicyclicLinkerCcd: 'SEZ',
    peptideBicyclicCysLayout: 'auto',
    peptideBicyclicRing1: 4,
    peptideBicyclicRing2: 6,
    peptideBicyclicRatio1: 15,
    peptideBicyclicRatio2: 50,
    peptideBicyclicRatio3: 100,
    isPeptideBicyclicFixTerminalCys: true,
    isPeptideBicyclicIncludeExtraCys: false,
    isPeptideOralDelivery: false,
    isPeptideSolubility: false,
    peptideBicyclicCys1Pos: 3,
    peptideBicyclicCys2Pos: 8,
    peptideBicyclicCys3Pos: 12,
    onBackendChange: noop,
    onSeedChange: noop,
    rfd4Spec: '',
    onRfd4SpecChange: noop,
    onLowVramChange: noop,
    onPeptideDesignModeChange: noop,
    onPeptideChiralityChange: noop,
    onPeptideDockingModeChange: noop,
    onPeptideStructureModeChange: noop,
    onPeptideLengthRange: noop,
    onPeptideUseInitialSequenceChange: noop,
    onPeptideInitialSequenceChange: noop,
    onPeptideSequenceMaskChange: noop,
    onPeptideIterationsChange: noop,
    onPeptidePopulationSizeChange: noop,
    onPeptideEliteSizeChange: noop,
    onPeptideResiduePoolChange: noop,
    onPeptideNonNaturalRangeChange: noop,
    onPeptideBicyclicLinkerCcdChange: noop,
    onPeptideBicyclicCysLayoutChange: noop,
    onPeptideBicyclicRingChange: noop,
    onPeptideBicyclicRatioChange: noop,
    onPeptideBicyclicFixTerminalCysChange: noop,
    onPeptideBicyclicIncludeExtraCysChange: noop,
    onPeptideOralDeliveryChange: noop,
    onPeptideSolubilityChange: noop,
    onPeptideBicyclicCys1PosChange: noop,
    onPeptideBicyclicCys2PosChange: noop,
    onPeptideBicyclicCys3PosChange: noop,
  };
  return renderToString(<WorkflowRuntimeSettingsSection {...props} {...overrides} />);
}

const SWITCH = /<input type="checkbox"([^>]*)\/><span>Permeability<\/span>/;
const TEXT = (html: string): string => html.split('<!-- -->').join('');

describe('permeability switch', () => {
  it('is an unchecked switch of the peptide settings until it is turned on', () => {
    const html = settings();
    expect(SWITCH.exec(html)?.[1]).toBe('');
    expect(html).toContain('<option value="linear">Linear</option>');
    expect(html).not.toContain('residues · residues');
  });

  it('keeps a selected custom residue available for fixed placement in permeability mode', () => {
    const html = settings({
      isPeptideOralDelivery: true,
      peptideResiduePool: [{ kind: 'custom', code: 'XAA', smiles: 'N[C@@H](CCCC)C(=O)O', label: 'Custom XAA' }],
      peptideFixedModifications: [{ position: 2, ccd: 'XAA' }]
    });
    expect(html).toContain('value="XAA" selected=""');
    expect(TEXT(html)).toContain('Custom XAA');
    expect(TEXT(html)).not.toContain('XAA — unavailable');
  });

  it('locks the profile in once it is on for a cyclic design', () => {
    const html = settings({ isPeptideOralDelivery: true });
    expect(SWITCH.exec(html)?.[1]).toBe(' checked=""');
    expect(html).toContain('<option value="linear" disabled="">Linear');
    expect(html).toContain('(turn off property ranking)');
    expect(html).toContain('title="Permeability supports L-peptides only"');
    expect(TEXT(html)).toContain('Cyclic · 6–12 residues · A V L I F P');
    expect(html).toContain('aria-label="Permeability guide"');
    expect(html).toContain('aria-label="Solubility guide"');
    expect(html).toContain('Fixed modifications');
    expect(html).toContain('Non-natural residue count');
    expect(html).not.toContain('Initial peptide structure');
    expect(html).not.toContain('20 natural');
    expect(html).not.toContain('including pinned positions');
    expect(TEXT(settings({ isPeptideOralDelivery: true, isPeptideUseInitialSequence: true }))).toContain('including pinned positions');
  });

  it('keeps bicyclic available and names its own length range', () => {
    const html = settings({ isPeptideOralDelivery: true, peptideDesignMode: 'bicyclic', peptideLengthMin: 8 });
    expect(html).toContain('<option value="bicyclic"');
    expect(html).not.toContain('<option value="bicyclic" disabled');
    expect(TEXT(html)).toContain('Bicyclic · 8–12 residues');
  });

  it('follows the read-only state of the form', () => {
    expect(SWITCH.exec(settings({ isPeptideOralDelivery: true, isEditable: false }))?.[1]).toBe(' disabled="" checked=""');
  });

  it('is not offered outside the peptide workflow', () => {
    expect(settings({ isPeptideDesignWorkflow: false })).not.toContain('Permeability');
  });
});

it.each([[false, false], [false, true], [true, false], [true, true]])(
  'keeps permeability %s and solubility %s independent',
  (isPeptideOralDelivery, isPeptideSolubility) => {
    const html = settings({ isPeptideOralDelivery, isPeptideSolubility });
    const solubility = /<input type="checkbox"([^>]*)\/><span>Solubility<\/span>/.exec(html);
    expect(solubility).not.toBeNull();
    expect(solubility?.[1].includes('checked')).toBe(isPeptideSolubility);
    expect(SWITCH.exec(html)?.[1].includes('checked')).toBe(isPeptideOralDelivery);
  }
);

it('offers custom structures at fixed positions independently of pool selection', () => {
  const html = settings({
    peptideCustomResidueLibrary: [{ ccd: 'U1234567', label: 'Saved residue', smiles: 'N[C@@H](CC)C(=O)O' }],
    peptideFixedModifications: [{ position: 2, ccd: 'U1234567' }]
  });
  expect(html).toContain('value="U1234567" selected=""');
  expect(html).toContain('Create custom residue…');
  expect(html).toContain('+ Custom residue');
});

it('offers Fixed and Fit for D-peptide docking', () => {
  expect(settings({})).toContain('Fit — D-peptides only');
  expect(settings({ isPredictionWorkflow: true })).not.toContain('value="score"');
  const html = settings({ peptideChirality: 'd', peptideDockingMode: 'fit' });
  expect(html).toContain('value="fixed">Fixed</option>');
  expect(html).toContain('value="fit" selected="">Fit</option>');
  expect(settings({ peptideChirality: 'd', backend: 'mol1' })).not.toContain('value="fit"');
});

it('requires a complete pose without pocket constraints for Score', () => {
  const prediction = { isPredictionWorkflow: true, isPeptideDesignWorkflow: false, chainCount: 2 };
  expect(settings({ ...prediction, templateCount: 1, protenix2DockMode: 'fit' })).toContain('value="fit" selected="">Fit</option>');
  expect(settings({ ...prediction, templateCount: 1 })).toContain('Score — upload every chain');
  expect(settings({ ...prediction, templateCount: 2, hasPocket: true })).toContain('Score — remove pocket constraints');
  const pose = settings({ ...prediction, templateCount: 2, protenix2DockMode: 'score' });
  expect(pose).toContain('value="score" selected="">Score</option>');
  expect(pose).toContain('Fixed — leave one peptide untemplated');
  expect(settings({ ...prediction, backend: 'protenix' })).not.toContain('value="score"');
});
