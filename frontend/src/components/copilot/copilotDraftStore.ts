import { useSyncExternalStore } from 'react';

export interface CopilotDraftStore {
  get: () => string;
  set: (value: string) => void;
  subscribe: (listener: (value: string) => void) => () => void;
}

export function createCopilotDraftStore(initial: string = ''): CopilotDraftStore {
  let value = initial;
  const listeners = new Set<(value: string) => void>();
  return {
    get: () => value,
    set: (next: string) => {
      if (next === value) return;
      value = next;
      for (const listener of listeners) listener(value);
    },
    subscribe: (listener: (value: string) => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    }
  };
}

export function useCopilotDraft(store: CopilotDraftStore): string {
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}
