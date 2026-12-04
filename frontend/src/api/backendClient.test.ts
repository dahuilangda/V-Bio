import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { API_HEADERS } from './backendClient';

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key) => data.get(key) ?? null,
    key: (index) => [...data.keys()][index] ?? null,
    removeItem: (key) => void data.delete(key),
    setItem: (key, value) => void data.set(key, value)
  };
}

function sessionHeader(): string | undefined {
  return { ...API_HEADERS }['X-VBio-Session'];
}

function signIn(token: string): void {
  localStorage.setItem('vbio_session', JSON.stringify({ managementToken: token }));
}

describe('gateway headers', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', memoryStorage());
  });

  afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it('carry the signed-in session', () => {
    signIn('session-token');
    expect(sessionHeader()).toBe('session-token');
  });

  it('carry no session when signed out', () => {
    expect(sessionHeader()).toBeUndefined();
  });

  it('follow a sign-in, a renewed session and a sign-out', () => {
    expect(sessionHeader()).toBeUndefined();
    signIn('first');
    expect(sessionHeader()).toBe('first');
    signIn('second');
    expect(sessionHeader()).toBe('second');
    localStorage.clear();
    expect(sessionHeader()).toBeUndefined();
  });

  it('never carry a shared API token', () => {
    signIn('session-token');
    expect('X-API-Token' in { ...API_HEADERS }).toBe(false);
  });

  it('carry no session from a corrupted session record', () => {
    localStorage.setItem('vbio_session', '{not json');
    expect(sessionHeader()).toBeUndefined();
  });
});
