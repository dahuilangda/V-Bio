import { useEffect } from 'react';

const CHECK_INTERVAL_MS = 60_000;
const RELOADED_FOR_KEY = 'vbio:app-update-reloaded-for';

type Blocker = () => boolean;

const blockers = new Set<Blocker>();

export function trackReloadBlockers(blocker: Blocker): () => void {
  blockers.add(blocker);
  return () => {
    blockers.delete(blocker);
  };
}

export function useReloadBlockers(active: boolean): void {
  useEffect(() => trackReloadBlockers(() => active), [active]);
}

export function readEntryScript(html: string): string | null {
  const tag = /<script\b[^>]*\btype="module"[^>]*>/.exec(html)?.[0];
  return (tag && /\bsrc="([^"]+)"/.exec(tag)?.[1]) || null;
}

export type AppUpdateCheck = 'skipped' | 'current' | 'unavailable' | 'blocked' | 'reloaded';

export interface AppUpdateGuardOptions {
  baseUrl: string;
  runningEntry: () => string | null;
  fetchDocument: () => Promise<string | null>;
  reloadedFor: () => string | null;
  reload: (deployedEntry: string) => void;
  confirmReload: () => boolean;
  minIntervalMs: number;
  now?: () => number;
}

export function createAppUpdateGuard(options: AppUpdateGuardOptions) {
  const now = options.now ?? (() => Date.now());
  let lastCheckAt = Number.NEGATIVE_INFINITY;
  let declined: string | null = null;
  let inFlight: Promise<AppUpdateCheck> | null = null;

  const run = async (prompt: boolean): Promise<AppUpdateCheck> => {
    const running = options.runningEntry();
    if (!running) return 'skipped';
    let html: string | null;
    try {
      html = await options.fetchDocument();
    } catch {
      return 'unavailable';
    }
    const entry = html ? readEntryScript(html) : null;
    if (!entry) return 'unavailable';
    const deployed = new URL(entry, options.baseUrl).href;
    if (deployed === new URL(running, options.baseUrl).href) return 'current';
    if (options.reloadedFor() === deployed) return 'skipped';
    if ([...blockers].some((blocked) => blocked())) {
      if (!prompt || declined === deployed) return 'blocked';
      if (!options.confirmReload()) {
        declined = deployed;
        return 'blocked';
      }
    }
    options.reload(deployed);
    return 'reloaded';
  };

  return (prompt: boolean): Promise<AppUpdateCheck> => {
    if (inFlight) return inFlight;
    if (now() - lastCheckAt < options.minIntervalMs) return Promise.resolve('skipped');
    lastCheckAt = now();
    inFlight = run(prompt).finally(() => {
      inFlight = null;
    });
    return inFlight;
  };
}

function sessionStorageOrNull(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function installAppUpdateGuard(): { check: (prompt: boolean) => Promise<AppUpdateCheck>; dispose: () => void } {
  const storage = sessionStorageOrNull();
  const check = createAppUpdateGuard({
    baseUrl: document.baseURI,
    runningEntry: () => document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src ?? null,
    fetchDocument: async () => (await fetch(new URL('/', document.baseURI), { cache: 'no-store' })).text(),
    reloadedFor: () => storage?.getItem(RELOADED_FOR_KEY) ?? null,
    reload: (deployed) => {
      storage?.setItem(RELOADED_FOR_KEY, deployed);
      window.location.reload();
    },
    confirmReload: () => window.confirm('V-Bio has been updated. Reload now? Unsaved edits will be lost.'),
    minIntervalMs: CHECK_INTERVAL_MS
  });
  const onVisible = () => {
    if (document.visibilityState === 'visible') void check(true);
  };
  const onPageShow = (event: PageTransitionEvent) => {
    if (event.persisted) void check(true);
  };
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('pageshow', onPageShow);
  return {
    check,
    dispose: () => {
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('pageshow', onPageShow);
    }
  };
}
