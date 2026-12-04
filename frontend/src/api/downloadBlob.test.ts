import { afterEach, describe, expect, it, vi } from 'vitest';
import { downloadBlob } from './downloadBlob';

describe('downloadBlob', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('clicks an attached anchor and revokes the object URL afterwards', () => {
    const calls: string[] = [];
    const anchor = {
      href: '',
      download: '',
      click: () => calls.push('click'),
      remove: () => calls.push('remove')
    };
    vi.stubGlobal('document', {
      createElement: () => anchor,
      body: { appendChild: () => calls.push('append') }
    });
    vi.stubGlobal('URL', {
      createObjectURL: () => 'blob:results',
      revokeObjectURL: (url: string) => calls.push(`revoke:${url}`)
    });
    const blob = new Blob(['results'], { type: 'text/plain' });

    downloadBlob(blob, 'results.zip');

    expect(calls).toEqual(['append', 'click', 'remove', 'revoke:blob:results']);
    expect(anchor.href).toBe('blob:results');
    expect(anchor.download).toBe('results.zip');
  });
});
