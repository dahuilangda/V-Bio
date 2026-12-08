
export const INPUT_HISTORY_LIMIT = 50;

export interface InputHistoryNav {
  index: number;
  draft: string;
}

export function appendInputHistory(
  history: readonly string[],
  text: string,
  limit: number = INPUT_HISTORY_LIMIT
): string[] {
  const trimmed = String(text || '').trim();
  if (!trimmed) return [...history];
  if (history.length > 0 && history[history.length - 1] === trimmed) return [...history];
  const next = [...history, trimmed];
  return next.length > limit ? next.slice(next.length - limit) : next;
}

export function nextInputHistoryNav(
  history: readonly string[],
  current: InputHistoryNav | null,
  draft: string,
  direction: 'up' | 'down'
): { nav: InputHistoryNav | null; value: string } | null {
  if (history.length === 0) return null;
  if (direction === 'up') {
    const nextIndex = current ? current.index - 1 : history.length - 1;
    if (nextIndex < 0) return null;
    const startingDraft = current ? current.draft : draft;
    return { nav: { index: nextIndex, draft: startingDraft }, value: history[nextIndex] };
  }
  if (!current) return null;
  const nextIndex = current.index + 1;
  if (nextIndex >= history.length) {
    return { nav: null, value: current.draft };
  }
  return { nav: { index: nextIndex, draft: current.draft }, value: history[nextIndex] };
}

export function shouldNavigateHistory(
  direction: 'up' | 'down',
  value: string,
  caret: number
): boolean {
  const safeCaret = Math.max(0, Math.min(caret, value.length));
  if (direction === 'up') return !value.slice(0, safeCaret).includes('\n');
  return !value.slice(safeCaret).includes('\n');
}

function normalizeUserId(userId: string): string {
  return String(userId || 'anonymous').trim().toLowerCase() || 'anonymous';
}

function inputHistoryStorageKey(userId: string): string {
  return ['vbio:copilot-input-history:v1', normalizeUserId(userId), 'global'].join(':');
}

export function readStoredInputHistory(userId: string): string[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(inputHistoryStorageKey(userId));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string').slice(-INPUT_HISTORY_LIMIT)
      : [];
  } catch {
    return [];
  }
}

export function writeStoredInputHistory(userId: string, history: readonly string[]): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(
      inputHistoryStorageKey(userId),
      JSON.stringify(history.slice(-INPUT_HISTORY_LIMIT))
    );
  } catch {
  }
}
