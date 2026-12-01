import { afterEach, describe, expect, it, vi } from 'vitest';
import { createAppUpdateGuard, readEntryScript, trackReloadBlockers, type AppUpdateGuardOptions } from './appUpdate';

const BASE = 'http://vbio.test/';
const RUNNING = '/assets/index-running.js';
const DEPLOYED = '/assets/index-deployed.js';

const page = (entry: string) => `<div><script type="module" crossorigin src="${entry}"></script></div>`;

function setup(entry: string = DEPLOYED, overrides: Partial<AppUpdateGuardOptions> = {}) {
  let now = 0;
  let reloadedFor: string | null = null;
  const reload = vi.fn((deployed: string) => {
    reloadedFor = deployed;
  });
  const confirmReload = vi.fn(() => true);
  const fetchDocument = vi.fn(async () => page(entry));
  const check = createAppUpdateGuard({
    baseUrl: BASE,
    runningEntry: () => RUNNING,
    fetchDocument,
    reloadedFor: () => reloadedFor,
    reload,
    confirmReload,
    minIntervalMs: 60_000,
    now: () => now,
    ...overrides
  });
  return { check, reload, confirmReload, fetchDocument, advance: (ms: number) => { now += ms; } };
}

describe('readEntryScript', () => {
  it('reads the module entry of a document', () => {
    expect(readEntryScript(page(DEPLOYED))).toBe(DEPLOYED);
    expect(readEntryScript('<script src="/a.js" type="module"></script>')).toBe('/a.js');
  });

  it('ignores classic scripts and documents without an entry', () => {
    expect(readEntryScript('<script src="/app.js"></script>')).toBeNull();
    expect(readEntryScript('<script type="module">import "./a.js"</script>')).toBeNull();
    expect(readEntryScript('')).toBeNull();
  });
});

describe('createAppUpdateGuard', () => {
  const untrack: Array<() => void> = [];
  afterEach(() => {
    untrack.splice(0).forEach((stop) => stop());
  });
  const blockWith = (active: () => boolean) => {
    untrack.push(trackReloadBlockers(active));
  };

  it('reloads into the deployed build without asking when nothing is pending', async () => {
    const guard = setup();
    await expect(guard.check(false)).resolves.toBe('reloaded');
    expect(guard.reload).toHaveBeenCalledWith(BASE + DEPLOYED.slice(1));
    expect(guard.confirmReload).not.toHaveBeenCalled();
  });

  it('leaves the running build alone', async () => {
    const guard = setup(RUNNING);
    await expect(guard.check(true)).resolves.toBe('current');
    expect(guard.reload).not.toHaveBeenCalled();
  });

  it('asks once a deployed build before discarding pending work', async () => {
    blockWith(() => true);
    const guard = setup();
    guard.confirmReload.mockReturnValue(false);
    await expect(guard.check(true)).resolves.toBe('blocked');
    guard.advance(60_000);
    await expect(guard.check(true)).resolves.toBe('blocked');
    expect(guard.confirmReload).toHaveBeenCalledTimes(1);
    expect(guard.reload).not.toHaveBeenCalled();
  });

  it('reloads on request while work is pending', async () => {
    blockWith(() => true);
    const guard = setup();
    await expect(guard.check(true)).resolves.toBe('reloaded');
    expect(guard.reload).toHaveBeenCalledTimes(1);
  });

  it('never reloads or asks over pending work during navigation', async () => {
    blockWith(() => true);
    const guard = setup();
    await expect(guard.check(false)).resolves.toBe('blocked');
    expect(guard.confirmReload).not.toHaveBeenCalled();
  });

  it('reloads by itself once the pending work is gone', async () => {
    let pending = true;
    blockWith(() => pending);
    const guard = setup();
    guard.confirmReload.mockReturnValue(false);
    await expect(guard.check(true)).resolves.toBe('blocked');
    pending = false;
    guard.advance(60_000);
    await expect(guard.check(false)).resolves.toBe('reloaded');
    expect(guard.confirmReload).toHaveBeenCalledTimes(1);
  });

  it('stops tracking a blocker that is released', async () => {
    let pending = true;
    const stop = trackReloadBlockers(() => pending);
    const guard = setup();
    await expect(guard.check(false)).resolves.toBe('blocked');
    stop();
    pending = false;
    guard.advance(60_000);
    await expect(guard.check(false)).resolves.toBe('reloaded');
  });

  it('does not reload twice for a build it already reloaded into', async () => {
    const guard = setup();
    await expect(guard.check(false)).resolves.toBe('reloaded');
    guard.advance(60_000);
    await expect(guard.check(false)).resolves.toBe('skipped');
    expect(guard.reload).toHaveBeenCalledTimes(1);
  });

  it('checks at most once per interval', async () => {
    const guard = setup(RUNNING);
    await expect(guard.check(false)).resolves.toBe('current');
    await expect(guard.check(true)).resolves.toBe('skipped');
    expect(guard.fetchDocument).toHaveBeenCalledTimes(1);
    guard.advance(60_000);
    await expect(guard.check(false)).resolves.toBe('current');
    expect(guard.fetchDocument).toHaveBeenCalledTimes(2);
  });

  it('shares one request between concurrent checks', async () => {
    const guard = setup(RUNNING);
    await expect(Promise.all([guard.check(false), guard.check(true)])).resolves.toEqual(['current', 'current']);
    expect(guard.fetchDocument).toHaveBeenCalledTimes(1);
  });

  it('leaves the page alone when the deployed document cannot be read', async () => {
    const failing = setup(DEPLOYED, { fetchDocument: async () => { throw new Error('offline'); } });
    await expect(failing.check(false)).resolves.toBe('unavailable');
    const empty = setup(DEPLOYED, { fetchDocument: async () => '<html>proxy login</html>' });
    await expect(empty.check(false)).resolves.toBe('unavailable');
    expect(failing.reload).not.toHaveBeenCalled();
    expect(empty.reload).not.toHaveBeenCalled();
  });
});
