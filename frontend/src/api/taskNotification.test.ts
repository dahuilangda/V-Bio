import { describe, expect, it } from 'vitest';
import { appendTaskNotification } from './taskNotification';

describe('task notifications', () => {
  it('sends names with the notification address', () => {
    const form = new FormData();
    appendTaskNotification(form, { notifyEmail: ' me@example.org ', projectName: 'Project A', taskName: ' Run 1 ' });
    expect(form.get('notify_email')).toBe('me@example.org');
    expect(form.get('notify_project_name')).toBe('Project A');
    expect(form.get('notify_task_name')).toBe('Run 1');
  });

  it('omits the names when notifications are off', () => {
    const form = new FormData();
    appendTaskNotification(form, { projectName: 'Project A', taskName: 'Run 1' });
    expect([...form.keys()]).toEqual([]);
  });
});
