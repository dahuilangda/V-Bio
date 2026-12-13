const TICK_TIMEOUT_MS = 60_000;

export interface AdaptivePollIntervals {
  activeMs: number;
  idleMs: number;
}

export interface AdaptivePollSchedulerOptions {
  resolveIntervals: () => AdaptivePollIntervals | null;
  idleAfterUnchangedTicks: number;
  hiddenIntervalMultiplier: number;
  maxIntervalMs: number;
  tickOnStart?: boolean;
  tick: () => Promise<boolean>;
}

export interface AdaptivePollScheduler {
  start: () => void;
  stop: () => void;
}

export interface AdaptivePollSchedulerEnv {
  now: () => number;
  setTimer: (handler: () => void, timeoutMs: number) => number;
  clearTimer: (handle: number) => void;
  isDocumentVisible: () => boolean;
  onVisibilityChange: (handler: () => void) => () => void;
  random: () => number;
}

function createDefaultEnv(): AdaptivePollSchedulerEnv {
  return {
    now: () => Date.now(),
    setTimer: (handler, timeoutMs) => window.setTimeout(handler, timeoutMs),
    clearTimer: (handle) => window.clearTimeout(handle),
    isDocumentVisible: () =>
      typeof document === 'undefined' || document.visibilityState === 'visible',
    onVisibilityChange: (handler) => {
      if (typeof document === 'undefined') return () => undefined;
      document.addEventListener('visibilitychange', handler);
      return () => document.removeEventListener('visibilitychange', handler);
    },
    random: Math.random
  };
}

export function applyEqualJitter(delayMs: number, random: () => number): number {
  const half = delayMs / 2;
  return Math.round(half + random() * half);
}

export function createAdaptivePollScheduler(
  options: AdaptivePollSchedulerOptions,
  envInput?: Partial<AdaptivePollSchedulerEnv>
): AdaptivePollScheduler {
  const env = { ...createDefaultEnv(), ...envInput };
  const random = env.random;
  let timerHandle: number | null = null;
  let unsubscribeVisibility: (() => void) | null = null;
  let stopped = true;
  let chainScheduled = false;
  let tickInFlight = false;
  let consecutiveUnchanged = 0;
  let consecutiveErrors = 0;
  let lastTickCompletedAt = 0;
  let catchUpFiredForCurrentVisiblePeriod = false;
  let tickToken = 0;

  const computeDelayMs = (): number | null => {
    const intervals = options.resolveIntervals();
    if (!intervals) return null;
    const isQuiet = consecutiveUnchanged >= options.idleAfterUnchangedTicks;
    let baseMs = isQuiet ? intervals.idleMs : intervals.activeMs;
    baseMs *= Math.pow(2, consecutiveErrors);
    if (!env.isDocumentVisible()) {
      baseMs *= options.hiddenIntervalMultiplier;
    }
    baseMs = Math.min(baseMs, options.maxIntervalMs);
    return Math.max(0, applyEqualJitter(baseMs, random));
  };

  const scheduleNext = () => {
    if (stopped) return;
    const delayMs = computeDelayMs();
    if (delayMs === null) {
      chainScheduled = false;
      return;
    }
    if (timerHandle !== null) env.clearTimer(timerHandle);
    chainScheduled = true;
    timerHandle = env.setTimer(() => {
      void runTick();
    }, delayMs);
  };

  const runTick = async (): Promise<void> => {
    if (stopped || tickInFlight) return;
    tickInFlight = true;
    const token = ++tickToken;
    let watchdog: ReturnType<typeof setTimeout> | null = null;
    const stalled = new Promise<never>((_, reject) => {
      watchdog = setTimeout(() => reject(new Error('Poll tick timed out.')), TICK_TIMEOUT_MS);
    });
    try {
      const changed = await Promise.race([options.tick(), stalled]);
      consecutiveErrors = 0;
      consecutiveUnchanged = changed ? 0 : consecutiveUnchanged + 1;
    } catch {
      consecutiveUnchanged += 1;
      consecutiveErrors += 1;
    } finally {
      if (watchdog !== null) clearTimeout(watchdog);
      if (token !== tickToken) return;
      tickInFlight = false;
      lastTickCompletedAt = env.now();
      scheduleNext();
    }
  };

  const onVisibilityChange = () => {
    if (stopped || !chainScheduled) return;
    if (!env.isDocumentVisible()) {
      catchUpFiredForCurrentVisiblePeriod = false;
      return;
    }
    if (catchUpFiredForCurrentVisiblePeriod || tickInFlight) return;
    const intervals = options.resolveIntervals();
    if (!intervals) return;
    if (env.now() - lastTickCompletedAt < intervals.activeMs) return;
    catchUpFiredForCurrentVisiblePeriod = true;
    if (timerHandle !== null) {
      env.clearTimer(timerHandle);
      timerHandle = null;
    }
    void runTick();
  };

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      unsubscribeVisibility = env.onVisibilityChange(onVisibilityChange);
      if (options.tickOnStart) {
        void runTick();
      } else {
        scheduleNext();
      }
    },
    stop() {
      if (stopped) return;
      stopped = true;
      chainScheduled = false;
      if (timerHandle !== null) {
        env.clearTimer(timerHandle);
        timerHandle = null;
      }
      if (unsubscribeVisibility) {
        unsubscribeVisibility();
        unsubscribeVisibility = null;
      }
    }
  };
}
