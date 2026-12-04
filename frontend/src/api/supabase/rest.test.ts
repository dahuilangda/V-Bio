import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { API_HEADERS } from '../backendClient';
import { dataUrl, fetchData, request } from './rest';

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

function respond(status: number, body: string, headers: Record<string, string> = {}): Response {
  return new Response(body, { status, headers: { 'Content-Type': 'application/json', ...headers } });
}

describe('project data requests', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', memoryStorage());
    localStorage.setItem('vbio_session', JSON.stringify({ managementToken: 'session-token' }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('go to the gateway with the signed-in session', async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, '[{"id":"p1"}]'));
    vi.stubGlobal('fetch', fetchMock);
    await expect(request('/projects', undefined, { select: 'id', order: 'name' })).resolves.toEqual([{ id: 'p1' }]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/vbio-api/data/projects?select=id&order=name');
    expect((init.headers as Record<string, string>)['X-VBio-Session']).toBe('session-token');
    expect('X-API-Token' in (init.headers as Record<string, string>)).toBe(false);
  });

  it('send a write with its body and prefer header', async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, '[{"id":"p1","name":"x"}]'));
    vi.stubGlobal('fetch', fetchMock);
    await request('/projects', { method: 'PATCH', body: JSON.stringify({ name: 'x' }), headers: { Prefer: 'return=representation' } }, { id: 'eq.p1' });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/vbio-api/data/projects?id=eq.p1');
    expect(init.method).toBe('PATCH');
    expect(init.body).toBe('{"name":"x"}');
    expect(init.headers).toEqual({
      'Content-Type': 'application/json',
      Prefer: 'return=representation',
      'X-VBio-Session': 'session-token'
    });
  });

  it('report the status of a refused request', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond(403, '{"code":"42501","message":"permission denied"}')));
    await expect(request('/api_tokens')).rejects.toThrow('Data request failed (403)');
  });

  it('treat an empty body as an empty result and reject a malformed one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond(200, '')));
    await expect(request('/project_tasks', { method: 'DELETE' }, { id: 'eq.p1' })).resolves.toEqual([]);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>bad gateway</html>', { status: 200 })));
    await expect(request('/projects')).rejects.toThrow();
  });

  it('expose the count header of an exact count', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond(206, '[]', { 'Content-Range': '0-0/297' })));
    const res = await fetchData(dataUrl('/project_tasks', { select: 'id', limit: '1' }), { headers: { Prefer: 'count=exact' } });
    expect(res.headers.get('Content-Range')).toBe('0-0/297');
  });

  it('go out without a session when signed out', async () => {
    localStorage.clear();
    const fetchMock = vi.fn().mockResolvedValue(respond(401, '{"error":"Missing X-API-Token header"}'));
    vi.stubGlobal('fetch', fetchMock);
    await expect(request('/projects')).rejects.toThrow('Data request failed (401)');
    expect({ ...API_HEADERS }).toEqual({});
  });

  it('name a timeout as such', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    })));
    const outcome = expect(request('/projects')).rejects.toThrow('Data request timed out after 15000ms');
    await vi.advanceTimersByTimeAsync(15000);
    await outcome;
    vi.useRealTimers();
  });
});
