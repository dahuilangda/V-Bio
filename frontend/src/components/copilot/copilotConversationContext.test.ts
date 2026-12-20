import { describe, expect, it } from 'vitest';
import type { ProjectCopilotMessage } from '../../types/models';
import { buildCopilotConversationContext } from './copilotConversationContext';

function message(partial: Partial<ProjectCopilotMessage> & { role: ProjectCopilotMessage['role'] }): ProjectCopilotMessage {
  return {
    id: 'm1',
    user_id: null,
    context_type: 'task_detail',
    project_id: 'p1',
    project_task_id: null,
    session_id: 'default',
    role: partial.role,
    content: partial.content ?? '',
    metadata: partial.metadata,
    created_at: partial.created_at ?? '2026-08-17T00:00:00Z',
    updated_at: partial.created_at ?? '2026-08-17T00:00:00Z'
  } as ProjectCopilotMessage;
}

describe('buildCopilotConversationContext goal retention', () => {
  it('injects the persisted active goal into the planner context unconditionally', () => {
    const context = buildCopilotConversationContext(
      [message({ role: 'user', content: 'design a binder for CD73' })],
      {
        goal_text: 'design a bicyclic D-peptide binder for CD73',
        outline: ['pick the pocket', 'run the design'],
        plan_id: 'p-1',
        state: 'needs_input'
      }
    ) as { active_goal?: { goal_text: string; plan_id: string; state: string } };
    expect(context.active_goal?.goal_text).toBe('design a bicyclic D-peptide binder for CD73');
    expect(context.active_goal?.plan_id).toBe('p-1');
    expect(context.active_goal?.state).toBe('needs_input');
  });

  it('omits active_goal when no goal is persisted', () => {
    const context = buildCopilotConversationContext([
      message({ role: 'user', content: 'hello' })
    ]) as { active_goal?: unknown };
    expect('active_goal' in context).toBe(false);
  });
});

describe('buildCopilotConversationContext action resolutions', () => {
  it('carries recent confirmation receipts (system role) into the planner context', () => {
    const messages = [
      message({ role: 'user', content: 'fill the target' }),
      message({ role: 'assistant', content: 'found structures' }),
      message({
        role: 'system',
        metadata: {
          action_resolutions: [
            {
              plan_id: 'plan-1',
              operation_id: 'apply-target',
              skill: 'task_detail:apply_docking_target_structure',
              label: 'Apply structure as affinity target',
              status: 'failed',
              error: 'Could not download the structure (HTTP 404).'
            }
          ]
        }
      })
    ];
    const context = buildCopilotConversationContext(messages) as {
      recent_messages: unknown[];
      recent_action_resolutions: Array<Record<string, unknown>>;
    };
    expect(context.recent_messages).toHaveLength(2);
    const resolutions = context.recent_action_resolutions;
    expect(resolutions).toHaveLength(1);
    expect(resolutions[0].status).toBe('failed');
    expect(resolutions[0].skill).toBe('task_detail:apply_docking_target_structure');
    expect(resolutions[0].error).toContain('HTTP 404');
  });

  it('omits the resolutions key when no receipts exist', () => {
    const context = buildCopilotConversationContext([
      message({ role: 'user', content: 'hi' }),
      message({ role: 'assistant', content: 'hello' })
    ]);
    expect(context).not.toHaveProperty('recent_action_resolutions');
  });

  it('keeps only the most recent receipts, in chronological order, when receipts exceed the window', () => {
    const messages: ProjectCopilotMessage[] = [];
    for (let index = 0; index < 15; index += 1) {
      messages.push(
        message({
          role: 'system',
          metadata: {
            action_resolutions: [
              { plan_id: `p${index}`, operation_id: `op${index}`, skill: 's', label: '', status: 'applied' }
            ]
          }
        })
      );
    }
    const context = buildCopilotConversationContext(messages) as {
      recent_action_resolutions: Array<Record<string, unknown>>;
    };
    const resolutions = context.recent_action_resolutions;
    expect(resolutions.length).toBeLessThanOrEqual(12);
    const operationIds = resolutions.map((row) => row.operation_id);
    expect(operationIds.indexOf('op14')).toBe(operationIds.length - 1);
    expect(operationIds).not.toContain('op0');
  });

  it('ignores malformed receipt entries instead of failing the turn', () => {
    const context = buildCopilotConversationContext([
      message({
        role: 'system',
        metadata: {
          action_resolutions: [
            { plan_id: '', operation_id: 'op', status: 'applied' },
            { plan_id: 'p', operation_id: '', status: 'applied' },
            { plan_id: 'p', operation_id: 'op', status: 'unknown-status' },
            'not-an-object'
          ]
        }
      })
    ]);
    expect(context).not.toHaveProperty('recent_action_resolutions');
  });

  it('carries the action arguments so recovery/summary turns can cite what was applied', () => {
    const context = buildCopilotConversationContext([
      message({
        role: 'system',
        metadata: {
          action_resolutions: [
            {
              plan_id: 'plan-1',
              operation_id: 'apply-target',
              skill: 'task_detail:apply_docking_target_structure',
              label: 'Apply structure as docking target',
              status: 'applied',
              arguments: { structurePdbId: '1FBJ', fileName: '1FBJ.cif' }
            }
          ]
        }
      })
    ]) as {
      recent_action_resolutions: Array<Record<string, unknown>>;
    };
    const resolution = context.recent_action_resolutions[0];
    expect(resolution.arguments).toEqual({ structurePdbId: '1FBJ', fileName: '1FBJ.cif' });
  });
});

it('keeps page provenance and the latest corrections before the recent window', () => {
  const history = Array.from({ length: 1200 }, (_, i) => message({
    role: 'user', content: `change ${i} ${'a'.repeat(200)}`,
    metadata: { source_context_type: 'task_list', source_project_id: 'project' }
  }));
  const context = buildCopilotConversationContext(history);
  expect(context.summary).toContain('change 999 ');
  expect(context.omitted_messages).toBeGreaterThan(0);
  expect(context.recent_messages).toHaveLength(200);
  expect(context.recent_messages).toContainEqual(expect.objectContaining({ context_type: 'task_list', project_id: 'project' }));
});
