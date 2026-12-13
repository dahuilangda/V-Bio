import { useCallback, useEffect, useRef, useState } from 'react';
import {
  COMMAND_HISTORY_LIMIT,
  commandHistoryStorageKey,
  fallbackCopyText,
  maskCommandSecrets,
  readCommandHistoryFromStorage,
  restoreCommandSecrets,
  type CommandHistoryEntry
} from './apiAccessHelpers';

interface UseCommandClipboardOptions {
  onError?: (message: string) => void;
  onSuccess?: (message: string) => void;
  buildEntryContext?: () => Partial<CommandHistoryEntry>;
  userId?: string | null;
  secrets?: () => Array<string | null | undefined>;
}

export function useCommandClipboard(options: UseCommandClipboardOptions = {}) {
  const [copiedActionId, setCopiedActionId] = useState('');
  const [commandHistory, setCommandHistory] = useState<CommandHistoryEntry[]>(() => readCommandHistoryFromStorage(options.userId));
  const copiedResetTimerRef = useRef<number | null>(null);
  const optionsRef = useRef(options);
  optionsRef.current = options;

  useEffect(() => {
    setCommandHistory(readCommandHistoryFromStorage(options.userId));
  }, [options.userId]);

  const rememberCommandHistory = useCallback((label: string, rawCommand: string) => {
    const command = maskCommandSecrets(rawCommand, optionsRef.current.secrets?.() ?? []);
    setCommandHistory((prev) => {
      const ctx = optionsRef.current.buildEntryContext?.() ?? ({} as Partial<CommandHistoryEntry>);
      const entry: CommandHistoryEntry = {
        id: typeof globalThis.crypto?.randomUUID === 'function' ? globalThis.crypto.randomUUID() : `hist_${Date.now()}`,
        createdAt: new Date().toISOString(),
        label,
        command,
        workflow: 'prediction',
        backend: '',
        projectId: '',
        projectName: '',
        tokenId: '',
        tokenName: '',
        ...ctx,
      };
      const next = [entry, ...prev.filter((item) => !(item.label === label && item.command === command))].slice(0, COMMAND_HISTORY_LIMIT);
      try {
        window.localStorage.setItem(commandHistoryStorageKey(optionsRef.current.userId), JSON.stringify(next));
      } catch { }
      return next;
    });
  }, []);

  const copyText = useCallback(async (text: string, okMessage: string, historyLabel?: string, copyId?: string) => {
    const secrets = optionsRef.current.secrets?.() ?? [];
    const clipboardText = restoreCommandSecrets(text, secrets[0]);
    let copied = false;
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(clipboardText);
        copied = true;
      }
    } catch {
      copied = false;
    }
    if (!copied) copied = fallbackCopyText(clipboardText);
    if (!copied) {
      optionsRef.current.onError?.('Copy failed. Clipboard permission may be blocked in this context.');
      return;
    }
    if (historyLabel) rememberCommandHistory(historyLabel, text);
    if (copyId) {
      setCopiedActionId(copyId);
      if (copiedResetTimerRef.current !== null) window.clearTimeout(copiedResetTimerRef.current);
      copiedResetTimerRef.current = window.setTimeout(() => {
        setCopiedActionId((prev) => (prev === copyId ? '' : prev));
      }, 1200);
    }
    optionsRef.current.onSuccess?.(okMessage);
  }, [rememberCommandHistory]);

  const clearHistory = useCallback(() => {
    setCommandHistory([]);
    try { window.localStorage.removeItem(commandHistoryStorageKey(optionsRef.current.userId)); } catch { }
  }, []);

  return { copiedActionId, commandHistory, copyText, rememberCommandHistory, clearHistory, setCommandHistory };
}
