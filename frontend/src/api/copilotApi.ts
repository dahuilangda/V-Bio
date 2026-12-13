import { API_HEADERS, managementApiUrl, managementSessionHeader, requestManagement } from './backendClient';

function copilotSessionHeaders(): Record<string, string> {
  const token = managementSessionHeader();
  return token ? { 'X-VBio-Session': token } : {};
}
import type { CopilotPlanAction, CopilotPlannerQuestion, CopilotQuestionOption, CopilotTraceStep } from '../types/models';

const MAX_CONTEXT_STRING_CHARS = 100_000;
const MAX_CONTEXT_LIST_ITEMS = 2_000;
const MAX_CONTEXT_DICT_KEYS = 400;
const COPILOT_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif']);
const REDACTED_FILE_TEXT_KEYS = new Set([
  'content',
  'structure_text',
  'structuretext',
  'cif_text',
  'pdb_text',
  'sdf_text',
  'mol_text',
  'file_content',
  'filecontent',
  'raw',
  'blob',
  'bytes',
  'data'
]);
const FILE_METADATA_KEYS = new Set([
  'filename',
  'file_name',
  'format',
  'type',
  'mimetype',
  'size',
  'chainid',
  'chainids',
  'template_chain_id',
  'templatechainid',
  'target_chain_ids',
  'targetchainids'
]);

function normalizeContextKey(key: unknown): string {
  return String(key || '').trim().toLowerCase().replace(/[^a-z0-9_]/g, '');
}

function looksLikeFilePayload(value: Record<string, unknown>): boolean {
  return Object.keys(value).some((key) => FILE_METADATA_KEYS.has(normalizeContextKey(key)));
}

function compactContextString(value: string): string {
  if (value.length <= MAX_CONTEXT_STRING_CHARS) return value;
  return `${value.slice(0, MAX_CONTEXT_STRING_CHARS)}... [truncated, original_chars=${value.length}]`;
}

function sanitizeCopilotContextValue(value: unknown, depth = 0, parent: Record<string, unknown> | null = null, key?: unknown): unknown {
  if (depth > 8) return '[truncated: max depth reached]';
  const normalizedKey = normalizeContextKey(key);
  if (typeof value === 'string') {
    if (
      REDACTED_FILE_TEXT_KEYS.has(normalizedKey) &&
      (!parent || looksLikeFilePayload(parent) || value.length > MAX_CONTEXT_STRING_CHARS)
    ) {
      return `[omitted file/text payload, chars=${value.length}]`;
    }
    return compactContextString(value);
  }
  if (value === null || typeof value === 'boolean' || typeof value === 'number') return value;
  if (Array.isArray(value)) {
    const rows = value.slice(0, MAX_CONTEXT_LIST_ITEMS).map((item) => sanitizeCopilotContextValue(item, depth + 1));
    if (value.length > MAX_CONTEXT_LIST_ITEMS) rows.push({ _truncated_items: value.length - MAX_CONTEXT_LIST_ITEMS });
    return rows;
  }
  if (typeof value === 'object') {
    const input = value as Record<string, unknown>;
    const output: Record<string, unknown> = {};
    const entries = Object.entries(input);
    for (const [index, [childKey, childValue]] of entries.entries()) {
      if (index >= MAX_CONTEXT_DICT_KEYS) {
        output._truncated_keys = entries.length - MAX_CONTEXT_DICT_KEYS;
        break;
      }
      output[childKey] = sanitizeCopilotContextValue(childValue, depth + 1, input, childKey);
    }
    return output;
  }
  return compactContextString(String(value || ''));
}

function sanitizeCopilotContextPayload(payload: Record<string, unknown>): Record<string, unknown> {
  const sanitized = sanitizeCopilotContextValue(payload);
  return sanitized && typeof sanitized === 'object' && !Array.isArray(sanitized) ? sanitized as Record<string, unknown> : {};
}

export interface CopilotCapabilityHint {
  name: string;
  short: string;
  summary: string;
}

export interface CopilotConfig {
  enabled: boolean;
  completionEnabled: boolean;
  capabilities: CopilotCapabilityHint[];
  boundaries: string[];
}

const EMPTY_COPILOT_CONFIG: CopilotConfig = {
  enabled: false,
  completionEnabled: false,
  capabilities: [],
  boundaries: []
};

const COPILOT_CONFIG_TTL_MS = 5 * 60_000;
let copilotConfigCache: { at: number; value: Promise<CopilotConfig> } | null = null;

async function fetchCopilotConfig(): Promise<CopilotConfig> {
  const res = await requestManagement('/vbio-api/copilot/config', { method: 'GET', headers: API_HEADERS }, 10000);
  const payload = (await res.json().catch(() => ({}))) as Partial<CopilotConfig>;
  if (res.status === 404) return { ...EMPTY_COPILOT_CONFIG, enabled: true };
  if (!res.ok) return { ...EMPTY_COPILOT_CONFIG };
  return {
    enabled: payload.enabled === true,
    completionEnabled: payload.completionEnabled === true,
    capabilities: Array.isArray(payload.capabilities)
      ? payload.capabilities.map((item) => {
          const raw = item as unknown as Record<string, unknown>;
          return {
            name: String(raw?.name || ''),
            short: String(raw?.short || ''),
            summary: String(raw?.summary || '')
          };
        })
      : [],
    boundaries: Array.isArray(payload.boundaries) ? payload.boundaries : []
  };
}

export function getCopilotConfig(options: { force?: boolean } = {}): Promise<CopilotConfig> {
  const now = Date.now();
  if (!options.force && copilotConfigCache && now - copilotConfigCache.at < COPILOT_CONFIG_TTL_MS) {
    return copilotConfigCache.value;
  }
  const previous = copilotConfigCache?.value ?? null;
  const value = fetchCopilotConfig().catch((error: unknown) => {
    if (copilotConfigCache?.value === value) copilotConfigCache = null;
    if (previous) return previous;
    throw error;
  });
  copilotConfigCache = { at: now, value };
  return value;
}


export interface CopilotSettingsView {
  proxy: string;
  api_url: string;
  model: string;
  api_key_masked: string;
  has_api_key: boolean;
}

export interface CopilotTestSubResult {
  ok: boolean;
  detail: string;
  ms: number;
  skipped?: boolean;
}

export interface CopilotTestResult {
  proxy: CopilotTestSubResult;
  llm: CopilotTestSubResult;
}

const EMPTY_SETTINGS: CopilotSettingsView = {
  proxy: '',
  api_url: '',
  model: '',
  api_key_masked: '',
  has_api_key: false,
};

export async function getCopilotSettings(managementToken: string): Promise<CopilotSettingsView> {
  const res = await requestManagement(
    '/vbio-api/copilot/settings',
    { method: 'GET', headers: { ...API_HEADERS, 'X-VBio-Session': managementToken } },
    10000
  );
  const payload = (await res.json().catch(() => ({}))) as Partial<CopilotSettingsView> & { error?: string };
  if (!res.ok) throw new Error(payload.error || `Failed to load settings (HTTP ${res.status}).`);
  return {
    proxy: payload.proxy || '',
    api_url: payload.api_url || '',
    model: payload.model || '',
    api_key_masked: payload.api_key_masked || '',
    has_api_key: payload.has_api_key === true,
  };
}

export async function saveCopilotSettings(
  managementToken: string,
  input: { proxy?: string; api_url?: string; api_key?: string; model?: string }
): Promise<CopilotSettingsView> {
  const res = await requestManagement(
    '/vbio-api/copilot/settings',
    {
      method: 'POST',
      headers: { ...API_HEADERS, 'Content-Type': 'application/json', 'X-VBio-Session': managementToken },
      body: JSON.stringify(input),
    },
    15000
  );
  const payload = (await res.json().catch(() => ({}))) as { settings?: CopilotSettingsView; error?: string };
  if (!res.ok) throw new Error(payload.error || `Failed to save settings (HTTP ${res.status}).`);
  return payload.settings || { ...EMPTY_SETTINGS };
}

export async function testCopilotSettings(
  managementToken: string,
  input: { proxy?: string; api_url?: string; api_key?: string; model?: string }
): Promise<CopilotTestResult> {
  const res = await requestManagement(
    '/vbio-api/copilot/settings/test',
    {
      method: 'POST',
      headers: { ...API_HEADERS, 'Content-Type': 'application/json', 'X-VBio-Session': managementToken },
      body: JSON.stringify(input),
    },
    45000
  );
  const payload = (await res.json().catch(() => ({}))) as CopilotTestResult & { error?: string };
  if (!res.ok) throw new Error(payload.error || `Settings test failed (HTTP ${res.status}).`);
  return payload;
}


const COPILOT_TURN_STATES = new Set(['continue', 'await_confirmation', 'needs_input', 'complete', 'failed']);
const COPILOT_CONFIRMATION_EFFECTS = new Set(['create', 'update', 'delete', 'execute', 'navigate']);

export function parseCopilotTrace(value: unknown): CopilotTraceStep[] {
  if (!Array.isArray(value)) return [];
  const trace: CopilotTraceStep[] = [];
  for (const item of value) {
    if (!item || typeof item !== 'object') continue;
    const step = item as Record<string, unknown>;
    const event = String(step.event || '').trim();
    const round = Number(step.round);
    if (!event || !Number.isInteger(round)) continue;
    const detail = step.detail;
    trace.push({ round, event, ...(detail && typeof detail === 'object' ? { detail: detail as Record<string, unknown> } : {}) });
  }
  return trace;
}

export function parseCopilotQuestions(value: unknown): CopilotPlannerQuestion[] {
  if (!Array.isArray(value)) return [];
  const VALID_KINDS = new Set(['choice', 'confirm', 'freeform']);
  const questions: CopilotPlannerQuestion[] = [];
  for (const item of value) {
    if (!item || typeof item !== 'object') continue;
    const raw = item as Record<string, unknown>;
    const text = String(raw.text || '').trim();
    const kind = String(raw.kind || '').trim();
    if (!text || !VALID_KINDS.has(kind)) continue;
    const question: CopilotPlannerQuestion = { text, kind: kind as CopilotPlannerQuestion['kind'] };
    if (kind === 'choice') {
      const rawOptions = raw.options;
      if (!Array.isArray(rawOptions)) continue;
      const options = rawOptions
        .map((opt): CopilotQuestionOption | null => {
          if (!opt || typeof opt !== 'object') return null;
          const optRaw = opt as Record<string, unknown>;
          const label = String(optRaw.label || '').trim();
          const optValue = String(optRaw.value || '').trim();
          if (!label || !optValue) return null;
          const hint = String(optRaw.hint || '').trim();
          return { label, value: optValue, ...(hint ? { hint } : {}) };
        })
        .filter((opt): opt is CopilotQuestionOption => opt !== null);
      if (options.length < 2) continue;
      question.options = options;
    }
    if (typeof raw.defaultValue === 'string' && raw.defaultValue.trim()) {
      question.defaultValue = String(raw.defaultValue).trim();
    }
    if (typeof raw.allowOther === 'boolean') {
      question.allowOther = raw.allowOther;
    }
    questions.push(question);
  }
  return questions;
}

export interface CopilotTurnResult {
  content: string;
  actions: CopilotPlanAction[];
  state: 'continue' | 'await_confirmation' | 'needs_input' | 'complete' | 'failed';
  questions: CopilotPlannerQuestion[];
  planId: string;
  trace: CopilotTraceStep[];
  observations: Record<string, unknown>[];
  plan: { steps: string[]; current: number; done: boolean } | null;
}

export function validateCopilotTurnPayload(payload: Record<string, unknown>): CopilotTurnResult {
  const content = String(payload.content || '').trim();
  const state = String(payload.state || '').trim();
  const planId = String(payload.plan_id || '').trim();
  if (!content) throw new Error('Copilot returned an empty response. Try again.');
  if (!COPILOT_TURN_STATES.has(state)) throw new Error('Copilot returned an invalid response. Try again.');
  if (!planId) throw new Error('Copilot returned an invalid response. Try again.');
  const rawQuestions = payload.questions;
  const questions = parseCopilotQuestions(rawQuestions);
  const rawActions = payload.actions;
  if (!Array.isArray(rawActions)) {
    throw new Error('Copilot returned an invalid response. Try again.');
  }
  const operationKeys = new Set<string>();
  const actions = rawActions.map((item) => {
    if (!item || typeof item !== 'object') {
      throw new Error('Copilot returned an invalid response. Try again.');
    }
    const action = item as CopilotPlanAction;
    const operationId = String(action.operation_id || '').trim();
    const operationKey = `${planId}:${operationId}`;
    const effect = String(action.effect || '').trim();
    const actionArguments = action.arguments;
    const actionPayload = action.payload;
    if (
      String(action.plan_id || '').trim() !== planId ||
      !operationId ||
      !String(action.id || '').trim() ||
      !String(action.label || '').trim() ||
      !String(action.description || '').trim() ||
      typeof action.sequence !== 'number' || !Number.isInteger(action.sequence) ||
      operationKeys.has(operationKey) ||
      !COPILOT_CONFIRMATION_EFFECTS.has(effect) ||
      !actionArguments || typeof actionArguments !== 'object' || Array.isArray(actionArguments) ||
      !actionPayload || typeof actionPayload !== 'object' || Array.isArray(actionPayload) ||
      String(actionPayload.planId || '').trim() !== planId ||
      String(actionPayload.operationId || '').trim() !== operationId ||
      String(actionPayload.effect || '').trim() !== effect ||
      typeof actionPayload.destructive !== 'boolean' ||
      action.needs_confirmation !== true ||
      action.execute_now !== false
    ) {
      throw new Error('Copilot returned an invalid response. Try again.');
    }
    operationKeys.add(operationKey);
    return action;
  });
  const rawObservations = payload.observations;
  const observations: Record<string, unknown>[] = Array.isArray(rawObservations)
    ? rawObservations.filter(
        (item): item is Record<string, unknown> => !!item && typeof item === 'object' && !Array.isArray(item)
      )
    : [];
  const rawPlan = payload.plan;
  const plan =
    rawPlan && typeof rawPlan === 'object' && !Array.isArray(rawPlan) && Array.isArray((rawPlan as Record<string, unknown>).steps)
      ? {
          steps: ((rawPlan as Record<string, unknown>).steps as unknown[]).map((item) => String(item || '').trim()).filter(Boolean),
          current: Number((rawPlan as Record<string, unknown>).current) || 0,
          done: (rawPlan as Record<string, unknown>).done === true
        }
      : null;
  return {
    content,
    actions,
    state: state as CopilotTurnResult['state'],
    questions,
    planId,
    trace: parseCopilotTrace(payload.trace),
    observations,
    plan
  };
}

export async function requestCopilotTurn(input: {
  contextType: string;
  contextPayload: Record<string, unknown>;
  userId: string;
  username: string;
  content: string;
}): Promise<CopilotTurnResult> {
  const res = await requestManagement(
    '/vbio-api/copilot/turn',
    {
      method: 'POST',
      headers: {
        ...API_HEADERS,
        ...copilotSessionHeaders(),
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        context_type: input.contextType,
        context_payload: sanitizeCopilotContextPayload(input.contextPayload),
        user_id: input.userId,
        username: input.username,
        content: input.content
      })
    },
    180000
  );
  const payload = (await res.json()) as Record<string, unknown> & { error?: string };
  if (!res.ok) {
    throw new Error(payload.error || `Copilot request failed (HTTP ${res.status}).`);
  }
  return validateCopilotTurnPayload(payload);
}

export function parseOneTraceStep(value: unknown): CopilotTraceStep | null {
  if (!value || typeof value !== 'object') return null;
  const step = value as Record<string, unknown>;
  const event = String(step.event || '').trim();
  const round = Number(step.round);
  if (!event || !Number.isInteger(round)) return null;
  const detail = step.detail;
  return { round, event, ...(detail && typeof detail === 'object' ? { detail: detail as Record<string, unknown> } : {}) };
}

export function parseSseFrame(frame: string): { event: string; data: string } | null {
  let event = '';
  const dataLines: string[] = [];
  for (const rawLine of frame.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
    if (line.startsWith('event: ')) event = line.slice('event: '.length);
    else if (line.startsWith('data: ')) dataLines.push(line.slice('data: '.length));
  }
  return event ? { event, data: dataLines.join('') } : null;
}

function parseJsonSafe(value: string): unknown {
  try {
    return value ? JSON.parse(value) : null;
  } catch {
    return null;
  }
}

export interface CopilotTurnAttachment {
  id: string;
  name: string;
  type: string;
  size: number;
  mention?: string;
  mentioned?: boolean;
}

export function isCopilotImage(file: { type?: string }): boolean {
  return COPILOT_IMAGE_TYPES.has(String(file.type || '').toLowerCase());
}

export async function uploadCopilotImage(file: File, signal?: AbortSignal): Promise<CopilotTurnAttachment> {
  const form = new FormData();
  form.append('file', file);
  let res: Response;
  try {
    res = await fetch(managementApiUrl('/vbio-api/copilot/images'), {
      method: 'POST',
      headers: { ...copilotSessionHeaders() },
      body: form,
      signal
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error('Network error. Check your connection and try again.');
  }
  const payload = (await res.json().catch(() => ({}))) as Partial<CopilotTurnAttachment> & { error?: string };
  if (!res.ok || !payload.id) {
    throw new Error(payload.error || `The image could not be uploaded (HTTP ${res.status}).`);
  }
  return { id: payload.id, name: file.name, type: String(payload.type || file.type), size: Number(payload.size || file.size) };
}

export async function streamCopilotTurn(
  input: {
    contextType: string;
    contextPayload: Record<string, unknown>;
    userId: string;
    username: string;
    content: string;
    turnKey?: string;
    attachments?: CopilotTurnAttachment[];
    priorImageIds?: string[];
  },
  onTrace: (step: CopilotTraceStep) => void,
  signal?: AbortSignal,
  onTurnKey?: (turnKey: string) => void
): Promise<CopilotTurnResult> {
  const timeoutController = new AbortController();
  const timer = setTimeout(() => timeoutController.abort(), 180000);
  const onAbort = () => timeoutController.abort();

  if (signal) {
    if (signal.aborted) timeoutController.abort();
    else signal.addEventListener('abort', onAbort, { once: true });
  }

  let res: Response;
  try {
    res = await fetch(
      managementApiUrl('/vbio-api/copilot/stream'),
      {
        method: 'POST',
        headers: {
          ...API_HEADERS,
          ...copilotSessionHeaders(),
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          context_type: input.contextType,
          context_payload: sanitizeCopilotContextPayload(input.contextPayload),
          user_id: input.userId,
          username: input.username,
          content: input.content,
          ...(input.turnKey ? { turn_key: input.turnKey } : {}),
          ...(input.attachments?.length ? { copilot_attachments: input.attachments } : {}),
          ...(input.priorImageIds?.length ? { copilot_prior_images: input.priorImageIds } : {})
        }),
        signal: timeoutController.signal
      }
    );
  } catch (error) {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
    if (error instanceof DOMException && error.name === 'AbortError') {
      if (signal?.aborted) throw new DOMException('Aborted by user', 'AbortError');
      throw new Error('Copilot did not respond in time. Try again.');
    }
    throw error;
  }
  clearTimeout(timer);
  if (!res.ok) {
    signal?.removeEventListener('abort', onAbort);
    const payload = (await res.json().catch(() => ({}))) as { error?: string };
    throw new Error(payload.error || `Copilot request failed (HTTP ${res.status}).`);
  }
  if (!res.body) {
    signal?.removeEventListener('abort', onAbort);
    throw new Error('Copilot returned an empty response. Try again.');
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result: CopilotTurnResult | null = null;
  const STREAM_IDLE_TIMEOUT_MS = 180_000;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  let idleExpired = false;
  const clearIdle = () => {
    if (idleTimer !== null) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
  };
  try {
  for (;;) {
    clearIdle();
    idleTimer = setTimeout(() => {
      idleExpired = true;
      reader.cancel().catch(() => undefined);
    }, STREAM_IDLE_TIMEOUT_MS);
    const { done, value } = await reader.read();
    clearIdle();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let separator = buffer.indexOf('\n\n');
    while (separator >= 0) {
      const frame = buffer.slice(0, separator);
      buffer = buffer.slice(separator + 2);
      separator = buffer.indexOf('\n\n');
      const parsed = parseSseFrame(frame);
      if (!parsed) continue;
      if (parsed.event === 'control') {
        const control = (parseJsonSafe(parsed.data) as { turn_key?: string }) || {};
        const signed = String(control.turn_key || '').trim();
        if (signed && onTurnKey) onTurnKey(signed);
      } else if (parsed.event === 'trace') {
        const step = parseOneTraceStep(parseJsonSafe(parsed.data));
        if (step) onTrace(step);
      } else if (parsed.event === 'result') {
        result = validateCopilotTurnPayload((parseJsonSafe(parsed.data) as Record<string, unknown>) || {});
        break;
      } else if (parsed.event === 'error') {
        const errorPayload = (parseJsonSafe(parsed.data) as { error?: string }) || {};
        throw new Error(errorPayload.error || 'Copilot could not complete the request.');
      }
    }
    if (result) break;
  }
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError' && signal?.aborted) {
      throw new DOMException('Aborted by user', 'AbortError');
    }
    throw error;
  } finally {
    clearIdle();
    signal?.removeEventListener('abort', onAbort);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
  if (!result) {
    if (idleExpired) {
      throw new Error('Copilot stopped responding. Try again.');
    }
    throw new Error('The response was interrupted. Try again.');
  }
  return result;
}


export async function requestCopilotStop(input: { turnKey: string }): Promise<boolean> {
  try {
    const res = await fetch(managementApiUrl('/vbio-api/copilot/stop'), {
      method: 'POST',
      headers: { ...API_HEADERS, ...copilotSessionHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ turn_key: input.turnKey })
    });
    if (!res.ok) return false;
    const payload = (await res.json().catch(() => ({}))) as { stopped?: boolean };
    return payload.stopped === true;
  } catch {
    return false;
  }
}

export async function submitCopilotSteering(input: { turnKey: string; text: string }): Promise<boolean> {
  try {
    const res = await fetch(managementApiUrl('/vbio-api/copilot/steer'), {
      method: 'POST',
      headers: { ...API_HEADERS, ...copilotSessionHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ turn_key: input.turnKey, text: input.text })
    });
    if (!res.ok) return false;
    const payload = (await res.json().catch(() => ({}))) as { queued?: boolean };
    return payload.queued === true;
  } catch {
    return false;
  }
}

export async function requestCopilotCompletions(
  input: {
    contextType: string;
    contextPayload: Record<string, unknown>;
    userId: string;
    username: string;
    content: string;
  },
  signal?: AbortSignal
): Promise<string[] | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 4000);
  const onExternalAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }
  try {
    const res = await fetch(managementApiUrl('/vbio-api/copilot/complete'), {
      method: 'POST',
      headers: { ...API_HEADERS, ...copilotSessionHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({
        context_type: input.contextType,
        context_payload: sanitizeCopilotContextPayload(input.contextPayload),
        user_id: input.userId,
        username: input.username,
        content: input.content
      }),
      signal: controller.signal
    });
    if (!res.ok) return null;
    const payload = (await res.json().catch(() => ({}))) as {
      suggestion?: string;
      completions?: unknown;
    };
    if (Array.isArray(payload.completions)) {
      return payload.completions.filter((item): item is string => typeof item === 'string' && item.trim().length > 0);
    }
    return typeof payload.suggestion === 'string' && payload.suggestion.trim() ? [payload.suggestion] : [];
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onExternalAbort);
  }
}
