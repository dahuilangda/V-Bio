import { allowedConstraintTypesFor, engineSupportsFeature, type WorkflowKey } from '../config/engineCapabilities';
import type { CustomCcdMoleculeInput, InputComponent, PredictionSubmitInput } from '../types/models';
import { normalizeComponentSequence } from '../utils/projectInputs';
import { buildVirtualScreeningYaml, validateVirtualScreeningSmiles } from '../utils/virtualScreening';
import { buildPredictionYamlFromComponents, collectCustomCcdMoleculesFromComponents } from '../utils/yaml';
import { API_HEADERS, requestBackend } from './backendClient';
import { appendTaskNotification } from './taskNotification';

const SUBMIT_TIMEOUT_MESSAGE = 'Submission timed out before the server confirmed it. Check the task list in a moment; if the task is still missing, submit again.';

export interface PredictionSubmission {
  taskId: string;
  seed: number | null;
  msaMode: string | null;
}

export async function submitPrediction(input: PredictionSubmitInput): Promise<PredictionSubmission> {
  const workflow =
    input.workflow === 'peptide_design'
      ? 'peptide_design'
      : input.workflow === 'virtual_screening'
        ? 'virtual_screening'
        : 'prediction';
  const rawBackend = String(input.backend || 'boltz').trim().toLowerCase();
  const backend = rawBackend === 'nesso1' || rawBackend === 'nesso-1' ? 'nesso' : rawBackend;
  if (backend === 'nesso' && workflow !== 'virtual_screening') {
    throw new Error('Nesso-1 is available through the independent Virtual Screening workflow only.');
  }
  if (workflow === 'virtual_screening' && backend !== 'nesso') {
    throw new Error('Virtual Screening currently requires the Nesso-1 backend.');
  }
  const allowedConstraints = new Set(allowedConstraintTypesFor(backend, workflow as WorkflowKey));
  const constraintsForBackend = (input.constraints || []).filter((constraint) => allowedConstraints.has(constraint.type));
  const normalizedComponents = (input.components || [])
    .map((comp) => ({
      ...comp,
      sequence: normalizeComponentSequence(comp.type, comp.sequence)
    }))
    .filter((comp) => Boolean(comp.sequence));

  const compatComponents: InputComponent[] = [];
  const proteinSequence = normalizeComponentSequence('protein', input.proteinSequence || '');
  const ligandSmiles = normalizeComponentSequence('ligand', input.ligandSmiles || '');
  if (proteinSequence) {
    compatComponents.push({
      id: 'A',
      type: 'protein',
      numCopies: 1,
      sequence: proteinSequence,
      useMsa: Boolean(input.useMsa),
      cyclic: false
    });
  }
  if (ligandSmiles) {
    compatComponents.push({
      id: 'B',
      type: 'ligand',
      numCopies: 1,
      sequence: ligandSmiles,
      inputMethod: 'smiles'
    });
  }

  const componentsForYaml = normalizedComponents.length > 0 ? normalizedComponents : compatComponents;
  if (!componentsForYaml.length) {
    throw new Error('Please provide at least one non-empty component sequence before submitting.');
  }
  let yaml = '';
  if (workflow === 'virtual_screening') {
    const unsupportedTypes = Array.from(
      new Set(
        componentsForYaml
          .filter((component) => component.type !== 'protein' && component.type !== 'ligand')
          .map((component) => component.type)
      )
    );
    if (unsupportedTypes.length > 0) {
      throw new Error('Nesso-1 Virtual Screening accepts protein and ligand components only; DNA/RNA are not supported.');
    }
    const proteinComponents = componentsForYaml.filter((component) => component.type === 'protein');
    if (proteinComponents.length === 0) {
      throw new Error('Virtual Screening requires at least one target protein component.');
    }
    if (proteinComponents.some((component) => component.cyclic)) {
      throw new Error('Nesso-1 virtual screening does not support cyclic proteins.');
    }
    if (proteinComponents.some((component) => (component.modifications || []).length > 0)) {
      throw new Error('Nesso-1 virtual screening does not support modified protein residues.');
    }
    const contextSmiles = componentsForYaml
      .map((component, index) => ({ component, index }))
      .filter(({ component }) => component.type === 'ligand' && component.inputMethod !== 'ccd')
      .map(({ component, index }) => ({
        id: component.id || `context-ligand-${index + 1}`,
        name: `Context ligand ${index + 1}`,
        smiles: component.sequence,
        sourceIndex: index + 1
      }));
    if (contextSmiles.length > 0) {
      const contextValidation = await validateVirtualScreeningSmiles(contextSmiles);
      if (contextValidation.invalid.length > 0) {
        throw new Error(`Invalid context ligand: ${contextValidation.invalid[0].message}`);
      }
    }
    const screening = buildVirtualScreeningYaml({
      components: componentsForYaml,
      rawInput: input.virtualScreeningInput || ''
    });
    const validation = await validateVirtualScreeningSmiles(screening.compounds);
    if (validation.invalid.length > 0) {
      throw new Error(validation.invalid.slice(0, 3).map((item) => item.message).join(' '));
    }
    yaml = screening.yaml;
  }
  const supportsTemplates = engineSupportsFeature(backend, 'template', workflow as WorkflowKey);
  const templateUploads = supportsTemplates && Array.isArray(input.templateUploads) ? input.templateUploads : [];
  const yamlTemplates = templateUploads.map((item) => ({
    fileName: item.fileName,
    format: item.format,
    templateChainId: item.templateChainId,
    targetChainIds: item.targetChainIds
  }));
  const hasTemplateUploads = yamlTemplates.length > 0;
  const useMsaServer = !engineSupportsFeature(backend, 'msa', workflow as WorkflowKey)
    ? false
    : componentsForYaml.some((comp) => comp.type === 'protein' && comp.useMsa !== false);
  if (workflow !== 'virtual_screening') {
    yaml = buildPredictionYamlFromComponents(componentsForYaml, {
      constraints: constraintsForBackend,
      properties: input.properties,
      templates: yamlTemplates,
      preserveLigandSmiles: false
    });
  }

  const form = new FormData();
  const projectId = String(input.projectId || '').trim();
  if (!projectId) {
    throw new Error('Prediction requires the project id — the gateway rejects submits without it.');
  }
  form.append('project_id', projectId);
  const yamlFile = new File([yaml], 'config.yaml', { type: 'application/x-yaml' });
  form.append('yaml_file', yamlFile);
  form.append('backend', backend || 'boltz');
  form.append('workflow', workflow);
  form.append('use_msa_server', String(useMsaServer).toLowerCase());
  if (workflow !== 'virtual_screening' && input.properties) {
    form.append('properties', JSON.stringify(input.properties));
    if (backend !== 'nesso' && (input.properties.ligand || input.properties.binder)) {
      form.append('require_ipsae', 'true');
    }
  }
  if (workflow === 'peptide_design' && input.peptideDesignOptions) {
    form.append('peptide_design_options', JSON.stringify(input.peptideDesignOptions));
  }
  if (workflow === 'peptide_design' && input.peptideStructureUpload) {
    const up = input.peptideStructureUpload;
    form.append(
      'peptide_structure_file',
      new File([up.content], up.fileName, { type: 'application/octet-stream' })
    );
    form.append(
      'peptide_structure_meta',
      JSON.stringify({ format: up.format, chain_id: up.chainId || '' })
    );
  }
  const peptideTargetChainId = String(input.peptideDesignTargetChainId || '').trim();
  if (workflow === 'peptide_design' && peptideTargetChainId) {
    form.append('peptide_design_target_chain', peptideTargetChainId);
  }
  if (typeof input.seed === 'number' && Number.isFinite(input.seed)) {
    form.append('seed', String(Math.max(0, Math.floor(input.seed))));
  }
  if (workflow === 'prediction' && backend === 'protenix2dock') {
    form.append('protenix2dock_mode', input.protenix2DockMode ?? 'fixed');
  }
  form.append('low_vram', String(backend !== 'nesso' && input.lowVram === true));
  if (input.msaMode) {
    form.append('msa_mode', input.msaMode);
  }
  const rfd4Spec = String(input.rfd4Spec || '').trim();
  const proposerUsesRfd4 = String(
    input.peptideDesignOptions?.peptideProposerBackend || '').trim().toLowerCase() === 'rfd4';
  if (rfd4Spec && (backend === 'rfd4' || proposerUsesRfd4)) {
    form.append('rfd4_spec', rfd4Spec);
  }
  appendTaskNotification(form, input);
  const customCcdMolecules = (() => {
    if (!engineSupportsFeature(backend, 'custom_ccd', workflow as WorkflowKey)) return [];
    const merged = new Map<string, CustomCcdMoleculeInput>();
    for (const item of collectCustomCcdMoleculesFromComponents(componentsForYaml)) {
      const code = String(item.ccd || '').trim().toUpperCase();
      if (code) merged.set(code, item);
    }
    for (const item of input.customCcdMolecules || []) {
      const code = String(item.ccd || '').trim().toUpperCase();
      if (code) merged.set(code, item);
    }
    return Array.from(merged.values());
  })();
  if (customCcdMolecules.length > 0) {
    form.append('custom_ccd_molecules', JSON.stringify(customCcdMolecules));
  }
  if (hasTemplateUploads) {
    for (const item of templateUploads) {
      form.append(
        'template_files',
        new File([item.content], item.fileName, {
          type: 'application/octet-stream'
        })
      );
    }
  }
  form.append('priority', 'high');

  let res: Response;
  try {
    res = await requestBackend('/predict', {
      method: 'POST',
      headers: {
        ...API_HEADERS,
        Accept: 'application/json'
      },
      body: form
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : '';
    if (message.includes('Backend request timeout')) {
      throw new Error(SUBMIT_TIMEOUT_MESSAGE);
    }
    throw new Error('Could not reach the prediction service. Check your connection and try again.');
  }

  if (!res.ok) {
    const reason = (await res.json().catch(() => null)) as { error?: unknown } | null;
    throw new Error(
      typeof reason?.error === 'string' && reason.error
        ? `Could not submit the prediction: ${reason.error}`
        : `Could not submit the prediction (HTTP ${res.status}).`
    );
  }

  const data = (await res.json()) as { task_id?: string; seed?: number | null; msa_mode?: string | null };
  if (!data.task_id) {
    throw new Error('The server accepted the submission but did not return a task ID. Check the task list before submitting again.');
  }
  return {
    taskId: data.task_id,
    seed: typeof data.seed === 'number' && Number.isFinite(data.seed) ? data.seed : null,
    msaMode: typeof data.msa_mode === 'string' && data.msa_mode ? data.msa_mode : null
  };
}
