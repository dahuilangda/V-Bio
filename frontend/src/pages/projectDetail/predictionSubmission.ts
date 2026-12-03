import type { WorkflowKey } from '../../config/engineCapabilities';
import { getWorkflowDefinition } from '../../utils/workflows';
import type { MutableRefObject } from 'react';
import { submitPrediction, terminateTask } from '../../api/backendApi';
import { assignChainIdsForComponents } from '../../utils/chainAssignments';
import { extractPrimaryProteinAndLigand, normalizeProjectInputConfig, PEPTIDE_DESIGNED_LIGAND_TOKEN } from '../../utils/projectInputs';
import { buildQueuedPeptidePreviewFromOptions, PEPTIDE_TASK_PREVIEW_KEY } from '../../utils/peptideTaskPreview';
import { DOCKING_ENGINE_ID, DOCKING_ENGINE_REQUIRES_TEMPLATE, dockingEngineAvailable } from '../../utils/dockingEngine';
import type { CustomCcdMoleculeInput, InputComponent, PredictionConstraint, Project, ProjectInputConfig, ProjectTask, ProteinModification, ProteinTemplateUpload } from '../../types/models';
import { mergeTaskInputOptionsIntoProperties } from './projectTaskSnapshot';
import { selectedCustomResidueDefinitions } from './peptideCustomResidues';
import { pocketOptionsWithRestoredTemplate } from '../../utils/peptidePocket';
import { parseVirtualScreeningInput, validateVirtualScreeningSmiles } from '../../utils/virtualScreening';
import { normalizeTaskSummary } from '../../utils/taskMetadata';
import { firstBackboneSlotError } from '../../utils/constraintAtomOptions';
import { molHasAminoAcidBackbone, validateCustomResidueBackbone } from '../../utils/rdkitClient';

export type PredictionWorkspaceTab = 'results' | 'basics' | 'components' | 'constraints';

export interface PredictionDraftFields {
  taskName: string;
  taskSummary: string;
  backend: string;
  use_msa: boolean;
  msa_mode?: 'none' | 'uniref' | 'env';
  color_mode: string;
  inputConfig: ProjectInputConfig;
}

export interface PredictionSubmitDeps {
  notifyEmailOverride?: string;
  notifyEmailFallback?: string;
  project: Project;
  draft: PredictionDraftFields;
  isPeptideDesignWorkflow?: boolean;
  isVirtualScreeningWorkflow?: boolean;
  workspaceTab: PredictionWorkspaceTab;
  proteinTemplates: Record<string, ProteinTemplateUpload>;
  customResidueLibrary?: CustomCcdMoleculeInput[];
  submitInFlightRef: MutableRefObject<boolean>;
  runRedirectTimerRef: MutableRefObject<number | null>;
  runSuccessNoticeTimerRef: MutableRefObject<number | null>;
  setWorkspaceTab: (value: PredictionWorkspaceTab) => void;
  setSubmitting: (value: boolean) => void;
  setError: (value: string | null) => void;
  setRunRedirectTaskId: (value: string | null) => void;
  setRunSuccessNotice: (value: string | null) => void;
  setDraft: (value: PredictionDraftFields) => void;
  setSavedDraftFingerprint: (value: string) => void;
  setSavedComputationFingerprint: (value: string) => void;
  setSavedTemplateFingerprint: (value: string) => void;
  setRunMenuOpen: (value: boolean) => void;
  syncWorkspaceTaskRow: (taskRowId: string) => void;
  setProjectTasks: (updater: (prev: ProjectTask[]) => ProjectTask[]) => void;
  setProject: (updater: (prev: Project | null) => Project | null) => void;
  setStatusInfo: (value: Record<string, unknown> | null) => void;
  showRunQueuedNotice: (message: string) => void;
  normalizeConfigForBackend: (
    inputConfig: ProjectInputConfig, backend: string, workflow?: WorkflowKey
  ) => ProjectInputConfig;
  listIncompleteComponentOrders: (components: InputComponent[]) => number[];
  validateComponents: (components: InputComponent[]) => string | null;
  computeUseMsaFlag: (components: InputComponent[], fallback?: boolean) => boolean;
  createDraftFingerprint: (draft: PredictionDraftFields) => string;
  createComputationFingerprint: (draft: PredictionDraftFields) => string;
  createProteinTemplatesFingerprint: (templates: Record<string, ProteinTemplateUpload>) => string;
  addTemplatesToTaskSnapshotComponents: (
    components: InputComponent[],
    templates: Record<string, ProteinTemplateUpload>
  ) => InputComponent[];
  persistDraftTaskSnapshot: (
    normalizedConfig: ProjectInputConfig,
    options?: {
      statusText?: string;
      reuseTaskRowId?: string | null;
      snapshotComponents?: InputComponent[];
      proteinSequenceOverride?: string;
      ligandSmilesOverride?: string;
    }
  ) => Promise<ProjectTask>;
  resolveEditableDraftTaskRowId: () => string | null;
  rememberTemplatesForTaskRow: (taskRowId: string | null, templates: Record<string, ProteinTemplateUpload>) => void;
  patch: (payload: Partial<Project>) => Promise<Project | null>;
  patchTask: (taskRowId: string, payload: Partial<ProjectTask>) => Promise<ProjectTask | null>;
  updateProjectTask: (taskRowId: string, payload: Partial<ProjectTask>) => Promise<ProjectTask>;
  findProjectTaskByTaskId: (taskId: string, projectId?: string) => Promise<ProjectTask | null>;
  deleteProjectTask: (taskRowId: string) => Promise<void>;
  sortProjectTasks: (rows: ProjectTask[]) => ProjectTask[];
  saveProjectInputConfig: (projectId: string, config: ProjectInputConfig) => void;
}

function resolveComponentIdByChainId(components: InputComponent[], chainId: string): string | null {
  const normalizedChainId = String(chainId || '').trim();
  if (!normalizedChainId || normalizedChainId === PEPTIDE_DESIGNED_LIGAND_TOKEN) return null;
  const assignments = assignChainIdsForComponents(components);
  for (let index = 0; index < assignments.length; index += 1) {
    const chainIds = assignments[index] || [];
    if (!chainIds.includes(normalizedChainId)) continue;
    return components[index]?.id || null;
  }
  return null;
}

// Reject constraints referencing a chain not present in the components; a stale
// reference is silently mis-resolved downstream and crashes the predictor. No
// auto-fix: the user must correct or remove the broken constraint.
function findInvalidConstraintChainReference(
  config: ProjectInputConfig,
  components: InputComponent[]
): string | null {
  const constraints = config.constraints || [];
  if (constraints.length === 0) return null;
  const validChainIds = new Set(
    assignChainIdsForComponents(components)
      .flat()
      .map((id) => String(id || '').trim())
      .filter(Boolean)
  );
  validChainIds.add(PEPTIDE_DESIGNED_LIGAND_TOKEN);

  type Ref = { chain: string; residue: number; label: string };
  const refsFor = (constraint: PredictionConstraint): Ref[] => {
    if (constraint.type === 'bond') {
      return [
        { chain: constraint.atom1_chain, residue: constraint.atom1_residue, label: 'Atom 1' },
        { chain: constraint.atom2_chain, residue: constraint.atom2_residue, label: 'Atom 2' }
      ];
    }
    if (constraint.type === 'contact') {
      return [
        { chain: constraint.token1_chain, residue: constraint.token1_residue, label: 'Token 1' },
        { chain: constraint.token2_chain, residue: constraint.token2_residue, label: 'Token 2' }
      ];
    }
    const refs: Ref[] = [{ chain: constraint.binder, residue: 1, label: 'Binder' }];
    constraint.contacts.forEach(([chain, residue], index) => {
      refs.push({ chain: String(chain || ''), residue: Number(residue) || 0, label: `Contact ${index + 1}` });
    });
    return refs;
  };

  for (let index = 0; index < constraints.length; index += 1) {
    for (const ref of refsFor(constraints[index])) {
      const chain = String(ref.chain || '').trim();
      if (!chain) continue;
      if (!validChainIds.has(chain)) {
        return `Constraint ${index + 1} references chain "${chain}" (${ref.label}) that does not match any component. Fix or remove it before running.`;
      }
    }
  }
  return null;
}

function buildQueuedPeptideDesignConfidenceSnapshot(options: ProjectInputConfig['options']): Record<string, unknown> {
  const requestOptions: Record<string, unknown> = {
    ...options
  };
  const peptideDesign: Record<string, unknown> = {};

  const designMode = options.peptideDesignMode;
  if (designMode) {
    requestOptions.peptide_design_mode = designMode;
    peptideDesign.design_mode = designMode;
  }
  if (typeof options.peptideLengthMin === 'number' && typeof options.peptideLengthMax === 'number') {
    requestOptions.peptide_length_min = Math.max(0, Math.floor(options.peptideLengthMin));
    requestOptions.peptide_length_max = Math.max(0, Math.floor(options.peptideLengthMax));
    peptideDesign.binder_length = options.peptideLengthMax;
  } else if (typeof options.peptideBinderLength === 'number' && Number.isFinite(options.peptideBinderLength)) {
    requestOptions.peptide_binder_length = options.peptideBinderLength;
    peptideDesign.binder_length = Math.max(0, Math.floor(options.peptideBinderLength));
  }
  if (typeof options.peptideIterations === 'number' && Number.isFinite(options.peptideIterations)) {
    requestOptions.peptide_iterations = options.peptideIterations;
    peptideDesign.iterations = Math.max(0, Math.floor(options.peptideIterations));
    peptideDesign.total_generations = Math.max(0, Math.floor(options.peptideIterations));
    peptideDesign.current_generation = 0;
  }
  if (typeof options.peptidePopulationSize === 'number' && Number.isFinite(options.peptidePopulationSize)) {
    requestOptions.peptide_population_size = options.peptidePopulationSize;
    peptideDesign.population_size = Math.max(0, Math.floor(options.peptidePopulationSize));
  }
  if (typeof options.peptideEliteSize === 'number' && Number.isFinite(options.peptideEliteSize)) {
    requestOptions.peptide_elite_size = options.peptideEliteSize;
    peptideDesign.elite_size = Math.max(0, Math.floor(options.peptideEliteSize));
  }

  peptideDesign.current_status = 'queued';
  peptideDesign.status_message = 'Task submitted and waiting in queue';

  const progressSnapshot: Record<string, unknown> = {
    current_status: peptideDesign.current_status,
    status_message: peptideDesign.status_message
  };
  if (typeof peptideDesign.current_generation === 'number') progressSnapshot.current_generation = peptideDesign.current_generation;
  if (typeof peptideDesign.total_generations === 'number') progressSnapshot.total_generations = peptideDesign.total_generations;

  return {
    request: {
      options: requestOptions
    },
    peptide_design: peptideDesign,
    progress: progressSnapshot
  };
}

function buildPredictionSubmissionConfig(
  normalizedConfig: ProjectInputConfig,
  isPeptideDesignWorkflow: boolean
): ProjectInputConfig {
  if (!isPeptideDesignWorkflow) return normalizedConfig;
  const ligandSelector = String(normalizedConfig.properties?.binder || normalizedConfig.properties?.ligand || '').trim();
  const designedLigandComponentId = resolveComponentIdByChainId(normalizedConfig.components, ligandSelector);
  const filteredComponents = designedLigandComponentId
    ? normalizedConfig.components.filter((component) => component.id !== designedLigandComponentId)
    : normalizedConfig.components;
  return {
    ...normalizedConfig,
    components: filteredComponents,
    properties: {
      ...normalizedConfig.properties,
      affinity: false,
      ligand: PEPTIDE_DESIGNED_LIGAND_TOKEN,
      binder: PEPTIDE_DESIGNED_LIGAND_TOKEN
    }
  };
}

// Validate drawn custom residues with the same RDKit SMARTS the editor and the backend use, so a
// missing backbone or a wrong manual assignment fails at submit with a precise message instead of
// wasting a GPU run. Covers protein modifications (all workflows) and the peptide-design pool
// (workflow-gated).
async function validateAllCustomResidueBackbones(
  components: InputComponent[],
  options: ProjectInputConfig['options'],
  isPeptideDesignWorkflow: boolean
): Promise<string | null> {
  for (const [componentIndex, comp] of components.entries()) {
    if (comp.type !== 'protein') continue;
    const modifications = (comp as { modifications?: ProteinModification[] }).modifications || [];
    for (const mod of modifications) {
      if (mod.inputMethod !== 'jsme') continue;
      const smiles = String(mod.smiles || '').trim();
      if (!smiles) continue;
      if (!(await molHasAminoAcidBackbone(smiles, true))) {
        return `Component ${componentIndex + 1} (protein): custom modification at position ${mod.position} must include an amino-acid backbone.`;
      }
      if (!mod.backbone) continue;
      const first = firstBackboneSlotError(await validateCustomResidueBackbone(smiles, mod.backbone, Boolean(mod.cTerminalAmidated)));
      if (first) return `Custom residue ${mod.ccd || '(unnamed)'} (position ${mod.position}): ${first}`;
    }
  }
  if (isPeptideDesignWorkflow) {
    for (const def of selectedCustomResidueDefinitions(options)) {
      const smiles = String(def.smiles || '').trim();
      if (!smiles) continue;
      if (!(await molHasAminoAcidBackbone(smiles, true))) {
        return `Custom residue ${def.ccd}: must include an amino-acid backbone.`;
      }
      if (!def.backbone) continue;
      const first = firstBackboneSlotError(await validateCustomResidueBackbone(smiles, def.backbone, Boolean(def.cTerminalAmidated)));
      if (first) return `Custom residue ${def.ccd}: ${first}`;
    }
  }
  return null;
}

export async function submitPredictionTaskFromDraft(deps: PredictionSubmitDeps): Promise<void> {
  const {
    notifyEmailOverride,
    notifyEmailFallback,
    project,
    draft,
    isPeptideDesignWorkflow = false,
    isVirtualScreeningWorkflow = false,
    proteinTemplates,
    submitInFlightRef,
    runRedirectTimerRef,
    runSuccessNoticeTimerRef,
    setWorkspaceTab,
    setSubmitting,
    setError,
    setRunRedirectTaskId,
    setRunSuccessNotice,
    setDraft,
    setSavedDraftFingerprint,
    setSavedComputationFingerprint,
    setSavedTemplateFingerprint,
    setRunMenuOpen,
    syncWorkspaceTaskRow,
    setProjectTasks,
    setProject,
    setStatusInfo,
    showRunQueuedNotice,
    normalizeConfigForBackend,
    listIncompleteComponentOrders,
    validateComponents,
    computeUseMsaFlag,
    createDraftFingerprint,
    createComputationFingerprint,
    createProteinTemplatesFingerprint,
    addTemplatesToTaskSnapshotComponents,
    persistDraftTaskSnapshot,
    resolveEditableDraftTaskRowId,
    rememberTemplatesForTaskRow,
    findProjectTaskByTaskId,
    deleteProjectTask,
    patch,
    patchTask,
    updateProjectTask,
    sortProjectTasks,
    saveProjectInputConfig
  } = deps;
  // in-flight guard before any await; try/finally releases it on every early return
  if (submitInFlightRef.current) return;
  submitInFlightRef.current = true;
  setSubmitting(true);
  try {

    const effectiveBackend = isVirtualScreeningWorkflow ? 'nesso' : draft.backend;
    const normalizedConfig = normalizeConfigForBackend(
      draft.inputConfig, effectiveBackend, getWorkflowDefinition(project.task_type).key);
    const submissionBaseConfig = isPeptideDesignWorkflow
      ? normalizeProjectInputConfig({ ...normalizedConfig, options: normalizedConfig.options })
      : normalizedConfig;
    let submissionConfig = buildPredictionSubmissionConfig(submissionBaseConfig, isPeptideDesignWorkflow);
    if (isVirtualScreeningWorkflow) {
      const proteins = submissionConfig.components.filter((component) => component.type === 'protein');
      const unsupported = submissionConfig.components.filter(
        (component) => component.type !== 'protein' && component.type !== 'ligand'
      );
      if (unsupported.length > 0) {
        setWorkspaceTab('components');
        setError('Nesso-1 Virtual Screening supports protein and ligand components only; remove DNA/RNA components.');
        return;
      }
      if (proteins.length === 0) {
        setWorkspaceTab('components');
        setError('Virtual Screening requires at least one target protein component.');
        return;
      }
      if (proteins.some((component) => component.cyclic || (component.modifications || []).length > 0)) {
        setWorkspaceTab('components');
        setError('Nesso-1 does not support cyclic or modified protein components.');
        return;
      }
      submissionConfig = {
        ...submissionConfig,
        components: submissionConfig.components.map((component) => component.type === 'protein'
          ? { ...component, useMsa: false, cyclic: false, modifications: [] }
          : component),
        constraints: [],
        properties: {
          affinity: false,
          target: null,
          ligand: null,
          binder: null
        },
        options: {
          ...submissionConfig.options,
          lowVram: false
        }
      };
    }
    const missingOrders = listIncompleteComponentOrders(submissionConfig.components);
    if (missingOrders.length > 0) {
      const maxShown = 3;
      const shown = missingOrders
        .slice(0, maxShown)
        .map((order) => `#${order}`)
        .join(', ');
      const suffix = missingOrders.length > maxShown ? ` and ${missingOrders.length - maxShown} more` : '';
      setWorkspaceTab('components');
      setError(`Please complete all components before running. Missing input: ${shown}${suffix}.`);
      return;
    }

    const activeComponents = submissionConfig.components;
    if (isPeptideDesignWorkflow) {
      // serialize the pocket against the actual target: a structure carries
      // chain-prefixed picks, a sequence-only target plain positions
      const targetHasStructure = activeComponents.some(
        (component) => component.type === 'protein'
          && Boolean(proteinTemplates[component.id]?.content?.trim())
      );
      submissionConfig = {
        ...submissionConfig,
        options: pocketOptionsWithRestoredTemplate(
          submissionConfig.options,
          targetHasStructure
        )
      };
    }
    const validationError = validateComponents(activeComponents);
    if (validationError) {
      setError(validationError);
      return;
    }
    if (isVirtualScreeningWorkflow) {
      const screeningInput = String(submissionConfig.options.virtualScreeningInput || '');
      const parsedScreening = parseVirtualScreeningInput(screeningInput);
      if (parsedScreening.errors.length > 0) {
        setWorkspaceTab('components');
        setError(parsedScreening.errors.slice(0, 3).join(' '));
        return;
      }
      if (parsedScreening.compounds.length === 0) {
        setWorkspaceTab('components');
        setError('Add at least one compound SMILES before running.');
        return;
      }
      if (parsedScreening.compounds.length > 200) {
        setWorkspaceTab('components');
        setError('Virtual Screening accepts at most 200 compounds per batch.');
        return;
      }
      const contextLigands = submissionConfig.components
        .map((component, index) => ({ component, index }))
        .filter(({ component }) => component.type === 'ligand' && component.inputMethod !== 'ccd')
        .map(({ component, index }) => ({
          id: component.id || `context-ligand-${index + 1}`,
          name: `Context ligand ${index + 1}`,
          smiles: component.sequence,
          sourceIndex: index + 1
        }));
      // 化合物与上下文配体合并校验一次
      const offset = parsedScreening.compounds.length;
      const combinedValidation = await validateVirtualScreeningSmiles([
        ...parsedScreening.compounds,
        ...contextLigands
      ]);
      const screeningInvalid = combinedValidation.invalid.filter((item) => item.index < offset);
      if (screeningInvalid.length > 0) {
        setWorkspaceTab('components');
        setError(screeningInvalid.slice(0, 3).map((item) => item.message).join(' '));
        return;
      }
      const contextInvalid = combinedValidation.invalid.filter((item) => item.index >= offset);
      if (contextInvalid.length > 0) {
        setWorkspaceTab('components');
        setError(`Invalid context ligand: ${contextInvalid[0].message}`);
        return;
      }
    }

    const constraintChainError = findInvalidConstraintChainReference(submissionConfig, activeComponents);
    if (constraintChainError) {
      setWorkspaceTab('constraints');
      setError(constraintChainError);
      return;
    }

    // block wrong backbone assignments at submit instead of wasting a GPU run
    const backboneError = await validateAllCustomResidueBackbones(activeComponents, submissionConfig.options, isPeptideDesignWorkflow);
    if (backboneError) {
      setWorkspaceTab('components');
      setError(backboneError);
      return;
    }

    if (
      effectiveBackend === DOCKING_ENGINE_ID
      && !dockingEngineAvailable(
        draft.inputConfig.components,
        proteinTemplates,
        draft.inputConfig.properties?.binder ?? draft.inputConfig.properties?.ligand
      )
    ) {
      setWorkspaceTab('components');
      setError(DOCKING_ENGINE_REQUIRES_TEMPLATE);
      return;
    }

    setError(null);
    if (runRedirectTimerRef.current !== null) {
      window.clearTimeout(runRedirectTimerRef.current);
      runRedirectTimerRef.current = null;
    }
    setRunRedirectTaskId(null);
    setRunSuccessNotice(null);
    if (runSuccessNoticeTimerRef.current !== null) {
      window.clearTimeout(runSuccessNoticeTimerRef.current);
      runSuccessNoticeTimerRef.current = null;
    }

    try {
      const { proteinSequence, ligandSmiles } = extractPrimaryProteinAndLigand(submissionConfig);
      const hasMsa = isVirtualScreeningWorkflow ? false : computeUseMsaFlag(activeComponents, draft.use_msa);
      // Derive msa_mode from the first protein component's setting (or project default)
      const firstProtein = activeComponents.find(c => c.type === 'protein');
      const msaMode: 'none' | 'uniref' | 'env' = isVirtualScreeningWorkflow
        ? 'none'
        : (firstProtein?.msaMode ?? (hasMsa ? 'uniref' : 'none'));
      const persistenceWarnings: string[] = [];
      const peptideCustomCcdMolecules = isPeptideDesignWorkflow
        ? selectedCustomResidueDefinitions(submissionConfig.options)
        : [];
      const persistedInputConfig = isVirtualScreeningWorkflow ? submissionConfig : submissionBaseConfig;
      const taskProteinTemplates = isVirtualScreeningWorkflow ? {} : proteinTemplates;

      saveProjectInputConfig(project.id, persistedInputConfig);
      const nextDraft: PredictionDraftFields = {
        taskName: draft.taskName.trim(),
        taskSummary: normalizeTaskSummary(draft.taskSummary),
        backend: effectiveBackend,
        use_msa: hasMsa,
        msa_mode: msaMode,
        color_mode: draft.color_mode === 'alphafold' ? 'alphafold' : 'default',
        inputConfig: persistedInputConfig
      };
      setDraft(nextDraft);
      setSavedDraftFingerprint(createDraftFingerprint(nextDraft));
      setSavedComputationFingerprint(createComputationFingerprint(nextDraft));
      setSavedTemplateFingerprint(createProteinTemplatesFingerprint(taskProteinTemplates));
      setRunMenuOpen(false);

      try {
        await patch({
          backend: nextDraft.backend,
          use_msa: nextDraft.use_msa,
          msa_mode: nextDraft.msa_mode ?? 'uniref',
          protein_sequence: proteinSequence,
          ligand_smiles: ligandSmiles,
          color_mode: nextDraft.color_mode,
          status_text: 'Draft saved'
        });
      } catch (draftPersistError) {
        persistenceWarnings.push(
          `saving draft failed: ${draftPersistError instanceof Error ? draftPersistError.message : 'unknown error'}`
        );
      }

      const submissionConfigWithTaskOptions: ProjectInputConfig = {
        ...submissionConfig,
        properties: mergeTaskInputOptionsIntoProperties(submissionConfig.properties, submissionConfig.options)
      };
      const snapshotComponents = addTemplatesToTaskSnapshotComponents(
        submissionConfigWithTaskOptions.components,
        taskProteinTemplates
      );
      const draftTaskRow = await persistDraftTaskSnapshot(submissionConfigWithTaskOptions, {
        statusText: 'Draft snapshot prepared for run',
        reuseTaskRowId: resolveEditableDraftTaskRowId(),
        snapshotComponents
      });
      rememberTemplatesForTaskRow(draftTaskRow.id, taskProteinTemplates);

      const activeAssignments = assignChainIdsForComponents(activeComponents);
      const templateUploads: NonNullable<Parameters<typeof submitPrediction>[0]['templateUploads']> = [];
      for (const [index, comp] of activeComponents.entries()) {
        if (comp.type !== 'protein') continue;
        const template = taskProteinTemplates[comp.id];
        if (!template) continue;
        if (!String(template.content || '').trim()) {
          throw new Error(
            `Template "${template.fileName}" file content is not available; re-upload the structure file before running.`
          );
        }
        const targetChainIds = activeAssignments[index] || [];
        const suffix = template.format === 'pdb' ? '.pdb' : '.cif';
        templateUploads.push({
          fileName: `template_${comp.id}${suffix}`,
          format: template.format,
          content: template.content,
          templateChainId: template.chainId,
          targetChainIds
        });
      }

      const taskId = await submitPrediction({
        projectId: project.id,
        projectName: project.name,
        proteinSequence,
        ligandSmiles,
        workflow: isPeptideDesignWorkflow
          ? 'peptide_design'
          : isVirtualScreeningWorkflow
            ? 'virtual_screening'
            : 'prediction',
        virtualScreeningInput: isVirtualScreeningWorkflow
          ? submissionConfig.options.virtualScreeningInput
          : undefined,
        components: activeComponents,
        constraints: submissionConfig.constraints,
        properties: submissionConfig.properties,
        peptideDesignOptions: isPeptideDesignWorkflow ? submissionConfig.options : undefined,
        peptideDesignTargetChainId: isPeptideDesignWorkflow ? submissionConfig.properties.target : null,
        peptideStructureUpload: isPeptideDesignWorkflow
          ? (submissionConfig.options as { peptideStructureUpload?: Parameters<typeof submitPrediction>[0]['peptideStructureUpload'] }).peptideStructureUpload ?? null
          : null,
        seed: submissionConfig.options.seed,
        msaMode,
        notifyEmail:
          notifyEmailOverride !== undefined
            ? notifyEmailOverride.trim() || undefined
            : submissionConfig.options.notifyEmail || notifyEmailFallback || undefined,
        backend: effectiveBackend,
        useMsa: hasMsa,
        templateUploads,
        customCcdMolecules: peptideCustomCcdMolecules.length > 0 ? peptideCustomCcdMolecules : undefined,
        lowVram: !isVirtualScreeningWorkflow && submissionConfig.options.lowVram === true,
        rfd4Spec:
          effectiveBackend === 'rfd4' && isPeptideDesignWorkflow
            ? String(submissionConfig.options.rfd4Spec || '').trim() || undefined
            : undefined
      });

      const queuedAt = new Date().toISOString();
      const queuedTaskProperties: ProjectTask['properties'] = (() => {
        if (!isPeptideDesignWorkflow) {
          return mergeTaskInputOptionsIntoProperties(submissionConfig.properties, submissionConfig.options);
        }
        const preview = buildQueuedPeptidePreviewFromOptions(submissionConfig.options as unknown as Record<string, unknown>);
        const propertiesWithTaskOptions = mergeTaskInputOptionsIntoProperties(
          submissionConfig.properties,
          submissionConfig.options
        );
        if (Object.keys(preview).length === 0) return propertiesWithTaskOptions;
        return {
          ...(propertiesWithTaskOptions as unknown as Record<string, unknown>),
          [PEPTIDE_TASK_PREVIEW_KEY]: preview
        } as unknown as ProjectTask['properties'];
      })();
      const queuedTaskPatch: Partial<ProjectTask> = {
        name: nextDraft.taskName.trim(),
        summary: nextDraft.taskSummary.trim(),
        task_id: taskId,
        task_state: 'QUEUED',
        status_text: 'Task submitted and waiting in queue',
        error_text: '',
        backend: effectiveBackend,
        seed: submissionConfig.options.seed ?? null,
        protein_sequence: proteinSequence,
        ligand_smiles: ligandSmiles,
        components: snapshotComponents,
        constraints: submissionConfig.constraints,
        properties: queuedTaskProperties,
        confidence: isPeptideDesignWorkflow
          ? buildQueuedPeptideDesignConfidenceSnapshot(submissionConfig.options)
          : {},
        affinity: {},
        structure_name: '',
        submitted_at: queuedAt,
        completed_at: null,
        duration_seconds: null
      };

      let syncedTaskRowId = draftTaskRow.id;
      try {
        if (draftTaskRow.id.startsWith('local-')) {
          await patchTask(draftTaskRow.id, queuedTaskPatch);
        } else {
          const queuedTaskRow = await updateProjectTask(draftTaskRow.id, queuedTaskPatch);
          setProjectTasks((prev) => sortProjectTasks(prev.map((row) => (row.id === queuedTaskRow.id ? queuedTaskRow : row))));
        }
      } catch (taskPersistError) {
        const conflictMessage = taskPersistError instanceof Error ? taskPersistError.message : String(taskPersistError);
        const isUniqueConflict = /PostgREST 409|23505|duplicate key|unique_project_tasks_task_id/i.test(conflictMessage);
        if (isUniqueConflict) {
          const existingRow = await findProjectTaskByTaskId(taskId, project.id);
          if (existingRow && existingRow.id !== draftTaskRow.id) {
            const adoptedRow = await updateProjectTask(existingRow.id, queuedTaskPatch);
            syncedTaskRowId = adoptedRow.id;
            rememberTemplatesForTaskRow(adoptedRow.id, taskProteinTemplates);
            await deleteProjectTask(draftTaskRow.id).catch(() => {});
            setProjectTasks((prev) => sortProjectTasks([
              adoptedRow,
              ...prev.filter((row) => row.id !== adoptedRow.id && row.id !== draftTaskRow.id)
            ]));
          } else {
            throw taskPersistError;
          }
        } else {
          terminateTask(taskId).catch(() => {});
          throw new Error(
            `Task submitted (${taskId}) but failed to persist queued task row: ${
              taskPersistError instanceof Error ? taskPersistError.message : 'unknown error'
            }`
          );
        }
      }

      const dbPayload: Partial<Project> = {
        task_id: taskId,
        task_state: 'QUEUED',
        status_text: 'Task submitted and waiting in queue',
        error_text: '',
        submitted_at: queuedAt,
        completed_at: null,
        duration_seconds: null
      };

      try {
        await patch(dbPayload);
      } catch (dbError) {
        setProject((prev) =>
          prev
            ? {
                ...prev,
                ...dbPayload
              }
            : prev
        );
        persistenceWarnings.push(`saving project state failed: ${dbError instanceof Error ? dbError.message : 'unknown error'}`);
      }
      setStatusInfo(null);
      setRunRedirectTaskId(null);
      syncWorkspaceTaskRow(syncedTaskRowId);
      if (persistenceWarnings.length > 0) {
        showRunQueuedNotice(`Task ${taskId.slice(0, 8)} queued with sync warning.`);
      } else {
        showRunQueuedNotice(`Task ${taskId.slice(0, 8)} queued.`);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to submit prediction.';
      if (runRedirectTimerRef.current !== null) {
        window.clearTimeout(runRedirectTimerRef.current);
        runRedirectTimerRef.current = null;
      }
      setRunRedirectTaskId(null);
      setError(message);
      throw err;
    }
  } finally {
    setSubmitting(false);
    submitInFlightRef.current = false;
  }
}

