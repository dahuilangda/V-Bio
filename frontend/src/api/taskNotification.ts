import type { TaskNotification } from '../types/models';
import { isValidNotifyEmail } from '../utils/projectInputs';

export function appendTaskNotification(form: FormData, input: TaskNotification) {
  const email = input.notifyEmail?.trim();
  if (!email || !isValidNotifyEmail(email)) return;
  form.set('notify_email', email);
  if (input.taskName?.trim()) form.set('notify_task_name', input.taskName.trim());
  if (input.projectName?.trim()) form.set('notify_project_name', input.projectName.trim());
}
