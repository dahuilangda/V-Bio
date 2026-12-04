import { describe, expect, it } from 'vitest';
import { readFiniteNumber, readObjectPath } from './recordReaders';

describe('readObjectPath', () => {
  const payload = { a: { b: 1 }, list: [1, 2] };

  it('walks dotted paths', () => {
    expect(readObjectPath(payload, 'a.b')).toBe(1);
    expect(readObjectPath(payload, 'a')).toEqual({ b: 1 });
    expect(readObjectPath(payload, 'missing.deep')).toBeUndefined();
  });

  it('does not index into arrays', () => {
    expect(readObjectPath(payload, 'list.0')).toBeUndefined();
  });
});

describe('readFiniteNumber', () => {
  it('accepts finite numbers and numeric strings', () => {
    expect(readFiniteNumber(12.5)).toBe(12.5);
    expect(readFiniteNumber(' 7 ')).toBe(7);
    expect(readFiniteNumber('')).toBe(0);
  });

  it('rejects everything else', () => {
    for (const value of [null, undefined, true, 'abc', Number.NaN, Number.POSITIVE_INFINITY, {}, []]) {
      expect(readFiniteNumber(value)).toBeNull();
    }
  });
});
