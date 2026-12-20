import type { ProjectCopilotMessage } from '../../types/models';
import { readActionResolutions, type CopilotActionResolution } from './copilotTraceUi';

const COPILOT_RECENT_CONTEXT_MESSAGES = 200;
const COPILOT_SUMMARY_SOURCE_MESSAGES = 800;
const COPILOT_CONTEXT_MESSAGE_CHARS = 6000;
const COPILOT_CONTEXT_SUMMARY_CHARS = 24_000;

const COPILOT_RECENT_ACTION_RESOLUTIONS = 12;

function compactCopilotText(value: unknown, limit: number): string {
  const text = String(value || '').replace(/\s+/g, ' ').trim();
  if (text.length <= limit) return text;
  return `${text.slice(0, limit)}...`;
}

function collectRecentActionResolutions(messages: ProjectCopilotMessage[]): CopilotActionResolution[] {
  const collected: CopilotActionResolution[] = [];
  for (let index = messages.length - 1; index >= 0 && collected.length < COPILOT_RECENT_ACTION_RESOLUTIONS; index -= 1) {
    const message = messages[index];
    if (message.role !== 'system') continue;
    const resolutions = readActionResolutions(message);
    for (let inner = resolutions.length - 1; inner >= 0 && collected.length < COPILOT_RECENT_ACTION_RESOLUTIONS; inner -= 1) {
      collected.unshift(resolutions[inner]);
    }
  }
  return collected;
}

export interface CopilotActiveGoal {
  goal_text: string;
  outline?: string[];
  plan_id?: string;
  state?: string;
}

export function buildCopilotConversationContext(
  messages: ProjectCopilotMessage[],
  activeGoal?: CopilotActiveGoal | null
): Record<string, unknown> {
  const visibleMessages = messages.filter((message) => message.role === 'user' || message.role === 'assistant');
  const actionResolutions = collectRecentActionResolutions(messages);
  if (visibleMessages.length === 0 && actionResolutions.length === 0 && !activeGoal?.goal_text) {
    return { compression: 'empty', recent_messages: [] };
  }
  const recent = visibleMessages.slice(-COPILOT_RECENT_CONTEXT_MESSAGES).map((message) => ({
    role: message.role,
    at: message.created_at,
    context_type: message.metadata?.source_context_type || message.context_type,
    project_id: message.metadata?.source_project_id ?? message.project_id,
    project_task_id: message.metadata?.source_project_task_id ?? message.project_task_id,
    content: compactCopilotText(message.content, COPILOT_CONTEXT_MESSAGE_CHARS)
  }));
  const older = visibleMessages.slice(0, Math.max(0, visibleMessages.length - COPILOT_RECENT_CONTEXT_MESSAGES));
  const summarySource = older.slice(-COPILOT_SUMMARY_SOURCE_MESSAGES);
  const lines: string[] = [];
  let remaining = COPILOT_CONTEXT_SUMMARY_CHARS;
  for (let i = summarySource.length - 1; i >= 0; i -= 1) {
    const message = summarySource[i];
    const page = message.metadata?.source_context_type || message.context_type;
    const line = `${page} · ${message.role}: ${compactCopilotText(message.content, 180)}`;
    if (line.length > remaining) break;
    lines.push(line);
    remaining -= line.length + 1;
  }
  return {
    compression: older.length > 0 ? 'summary_plus_recent' : 'recent_only',
    total_messages: visibleMessages.length,
    summarized_messages: lines.length,
    omitted_messages: older.length - lines.length,
    summary_source_messages: summarySource.length,
    summary: lines.reverse().join('\n'),
    recent_messages: recent,
    ...(activeGoal?.goal_text ? { active_goal: activeGoal } : {}),
    ...(actionResolutions.length > 0 ? { recent_action_resolutions: actionResolutions } : {})
  };
}
