import { describe, expect, it } from 'vitest';
import {
  applyEqualJitter,
  createAdaptivePollScheduler,
  type AdaptivePollSchedulerEnv
} from './adaptivePollScheduler';

function createHarness(randomValue = 0) {
  let nowMs = 1_000_000;
  let visible = true;
  let handleSeq = 0;
  let pending: { handle: number; handler: () => void; atMs: number } | null = null;
  let lastDelayMs: number | null = null;
  const visibilityHandlers = new Set<() => void>();

  const env: AdaptivePollSchedulerEnv = {
    now: () => nowMs,
    setTimer: (handler, timeoutMs) => {
      const handle = ++handleSeq;
      pending = { handle, handler, atMs: nowMs + timeoutMs };
      lastDelayMs = timeoutMs;
      return handle;
    },
    clearTimer: (handle) => {
      if (pending?.handle === handle) pending = null;
    },
    isDocumentVisible: () => visible,
    onVisibilityChange: (handler) => {
      visibilityHandlers.add(handler);
      return () => visibilityHandlers.delete(handler);
    },
    random: () => randomValue
  };

  return {
    env,
    get lastDelayMs() {
      return lastDelayMs;
    },
    get hasPendingTimer() {
      return pending !== null;
    },
    async advance(ms: number) {
      nowMs += ms;
      if (pending && nowMs >= pending.atMs) {
        const current = pending;
        pending = null;
        current.handler();
      }
      await Promise.resolve();
      await Promise.resolve();
    },
    elapse(ms: number) {
      nowMs += ms;
    },
    fireVisibilityChange() {
      for (const handler of [...visibilityHandlers]) handler();
    },
    setVisible(next: boolean) {
      visible = next;
      this.fireVisibilityChange();
    }
  };
}

interface HarnessOptions {
  activeMs?: number;
  idleMs?: number;
  idleAfterUnchangedTicks?: number;
  hiddenIntervalMultiplier?: number;
  maxIntervalMs?: number;
  tickOnStart?: boolean;
  pauseIntervalsOnce?: boolean;
  tickResults?: Array<boolean | 'error'>;
}

function createScheduler(harness: ReturnType<typeof createHarness>, options: HarnessOptions = {}) {
  const ticks: number[] = [];
  const scheduler = createAdaptivePollScheduler(
    {
      resolveIntervals: () => {
        if (options.pauseIntervalsOnce) {
          options.pauseIntervalsOnce = false;
          return null;
        }
        return {
          activeMs: options.activeMs ?? 5000,
          idleMs: options.idleMs ?? 12000
        };
      },
      idleAfterUnchangedTicks: options.idleAfterUnchangedTicks ?? 3,
      hiddenIntervalMultiplier: options.hiddenIntervalMultiplier ?? 2,
      maxIntervalMs: options.maxIntervalMs ?? 30000,
      tickOnStart: options.tickOnStart,
      tick: async () => {
        ticks.push(ticks.length);
        const result = options.tickResults?.shift();
        if (result === 'error') throw new Error('poll failed');
        return result ?? true;
      }
    },
    harness.env
  );
  return { scheduler, ticks };
}

describe('applyEqualJitter', () => {
  it('keeps half the delay and randomizes the rest (AWS equal jitter)', () => {
    expect(applyEqualJitter(5000, () => 0)).toBe(2500);
    expect(applyEqualJitter(5000, () => 1)).toBe(5000);
    expect(applyEqualJitter(5000, () => 0.5)).toBe(3750);
  });
});

describe('createAdaptivePollScheduler', () => {
  it('schedules the first tick at the jittered active interval', () => {
    const harness = createHarness(0);
    const { scheduler } = createScheduler(harness, { activeMs: 5000 });
    scheduler.start();
    expect(harness.lastDelayMs).toBe(2500);
    scheduler.stop();
  });

  it('ticks immediately on start when tickOnStart is set', async () => {
    const harness = createHarness(0);
    const { scheduler, ticks } = createScheduler(harness, { tickOnStart: true });
    scheduler.start();
    await harness.advance(0);
    expect(ticks).toHaveLength(1);
    expect(harness.hasPendingTimer).toBe(true);
    scheduler.stop();
  });

  it('drops to the idle cadence after consecutive unchanged ticks and recovers on change', async () => {
    const harness = createHarness(0);
    const { scheduler } = createScheduler(harness, {
      activeMs: 5000,
      idleMs: 12000,
      idleAfterUnchangedTicks: 3,
      tickResults: [true, false, false, false, true]
    });
    scheduler.start();

    await harness.advance(2500);
    expect(harness.lastDelayMs).toBe(2500);
    await harness.advance(2500);
    await harness.advance(2500);
    expect(harness.lastDelayMs).toBe(2500);
    await harness.advance(2500);
    expect(harness.lastDelayMs).toBe(6000);
    await harness.advance(6000);
    expect(harness.lastDelayMs).toBe(2500);
    scheduler.stop();
  });

  it('never overlaps ticks and measures the next delay from completion', async () => {
    const harness = createHarness(0);
    const ticks: number[] = [];
    const releaseRef: { current: (() => void) | null } = { current: null };
    const gated = createAdaptivePollScheduler(
      {
        resolveIntervals: () => ({ activeMs: 5000, idleMs: 12000 }),
        idleAfterUnchangedTicks: 3,
        hiddenIntervalMultiplier: 2,
        maxIntervalMs: 30000,
        tick: () => {
          ticks.push(ticks.length);
          return new Promise<boolean>((resolve) => {
            releaseRef.current = () => resolve(true);
          });
        }
      },
      harness.env
    );
    gated.start();
    await harness.advance(2500);
    expect(ticks).toHaveLength(1);
    await harness.advance(2500);
    expect(ticks).toHaveLength(1);
    releaseRef.current?.();
    await harness.advance(0);
    expect(ticks).toHaveLength(1);
    expect(harness.hasPendingTimer).toBe(true);
    gated.stop();
  });

  it('applies the hidden multiplier while the document is hidden', async () => {
    const harness = createHarness(0);
    const { scheduler } = createScheduler(harness, {
      activeMs: 5000,
      hiddenIntervalMultiplier: 2
    });
    scheduler.start();
    harness.setVisible(false);
    await harness.advance(2500);
    expect(harness.lastDelayMs).toBe(5000);
    harness.setVisible(true);
    scheduler.stop();
  });

  it('fires exactly one immediate catch-up tick on visibility regain when stale', async () => {
    const harness = createHarness(0);
    const { scheduler, ticks } = createScheduler(harness, { activeMs: 5000, tickOnStart: true });
    scheduler.start();
    await harness.advance(0);
    expect(ticks).toHaveLength(1);

    harness.setVisible(false);
    harness.elapse(10000);
    harness.setVisible(true);
    await harness.advance(0);
    expect(ticks).toHaveLength(2);
    harness.fireVisibilityChange();
    await harness.advance(0);
    expect(ticks).toHaveLength(2);
    scheduler.stop();
  });

  it('throttles the catch-up tick when the last tick is still fresh', async () => {
    const harness = createHarness(0);
    const { scheduler, ticks } = createScheduler(harness, { activeMs: 5000, tickOnStart: true });
    scheduler.start();
    await harness.advance(0);
    harness.setVisible(false);
    harness.elapse(1000);
    harness.setVisible(true);
    await harness.advance(0);
    expect(ticks).toHaveLength(1);
    scheduler.stop();
  });

  it('backs off exponentially on consecutive errors, capped, and resets on success', async () => {
    const harness = createHarness(0);
    const { scheduler } = createScheduler(harness, {
      activeMs: 5000,
      maxIntervalMs: 30000,
      tickResults: ['error', 'error', 'error', 'error', true]
    });
    scheduler.start();

    await harness.advance(2500);
    expect(harness.lastDelayMs).toBe(5000);
    await harness.advance(5000);
    expect(harness.lastDelayMs).toBe(10000);
    await harness.advance(10000);
    expect(harness.lastDelayMs).toBe(15000);
    await harness.advance(15000);
    expect(harness.lastDelayMs).toBe(15000);
    await harness.advance(15000);
    expect(harness.lastDelayMs).toBe(2500);
    scheduler.stop();
  });

  it('pauses the chain when resolveIntervals returns null and stays stopped', async () => {
    const harness = createHarness(0);
    const { scheduler, ticks } = createScheduler(harness, {
      tickOnStart: true,
      pauseIntervalsOnce: true
    });
    scheduler.start();
    await harness.advance(0);
    expect(ticks).toHaveLength(1);
    expect(harness.hasPendingTimer).toBe(false);
    harness.setVisible(false);
    harness.setVisible(true);
    await harness.advance(0);
    expect(ticks).toHaveLength(1);
    scheduler.stop();
  });

  it('stop() cancels the pending tick and double-stop is safe', async () => {
    const harness = createHarness(0);
    const { scheduler, ticks } = createScheduler(harness, { activeMs: 5000 });
    scheduler.start();
    scheduler.stop();
    scheduler.stop();
    await harness.advance(10000);
    expect(ticks).toHaveLength(0);
  });
});
