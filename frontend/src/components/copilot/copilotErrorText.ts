const TIMED_OUT = 'The request timed out. Check your connection and try again.';
const NETWORK = 'Network error. Check your connection and try again.';

export function describeCopilotError(err: unknown, fallback: string): string {
  const message = err instanceof Error ? err.message.trim() : '';
  if (!message) return fallback;
  if (/timed out/i.test(message)) return TIMED_OUT;
  const status = message.match(/\((\d{3})\)/);
  if (status) return `${fallback} (HTTP ${status[1]})`;
  if (/failed to fetch|networkerror/i.test(message)) return NETWORK;
  return message;
}
