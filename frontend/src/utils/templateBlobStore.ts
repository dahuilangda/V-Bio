import type { ProteinTemplateUpload } from '../types/models';

const DB_NAME = 'vbio_template_blobs_v1';
const STORE_NAME = 'blobs';
const DB_VERSION = 1;

let dbPromise: Promise<IDBDatabase | null> | null = null;

function openDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null);
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve) => {
    try {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME);
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {
        dbPromise = null;
        resolve(null);
      };
    } catch {
      dbPromise = null;
      resolve(null);
    }
  });
  return dbPromise;
}

function keyPrefix(projectId: string, scope: string): string {
  return `${projectId}::${scope}::`;
}

export async function saveTemplateBlobs(
  projectId: string,
  scope: string,
  templates: Record<string, ProteinTemplateUpload>
): Promise<void> {
  const pid = String(projectId || '').trim();
  const normalizedScope = String(scope || '').trim();
  if (!pid || !normalizedScope) return;
  const db = await openDb();
  if (!db) return;
  const prefix = keyPrefix(pid, normalizedScope);
  const activeKeys = new Set<string>();

  await new Promise<void>((resolve) => {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    const store = tx.objectStore(STORE_NAME);
    for (const [componentId, upload] of Object.entries(templates || {})) {
      const content = typeof upload?.content === 'string' ? upload.content : '';
      if (!componentId || !content.trim()) continue;
      const key = `${prefix}${componentId}`;
      activeKeys.add(key);
      store.put(content, key);
    }
    const cursorReq = store.openKeyCursor(IDBKeyRange.bound(prefix, `${prefix}\uffff`));
    cursorReq.onsuccess = () => {
      const cursor = cursorReq.result;
      if (!cursor) return;
      const key = String(cursor.key);
      if (!activeKeys.has(key)) {
        store.delete(cursor.key);
      }
      cursor.continue();
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => resolve();
    tx.onabort = () => resolve();
  });
}

export async function loadTemplateBlobs(
  projectId: string,
  scope: string
): Promise<Record<string, string>> {
  const pid = String(projectId || '').trim();
  const normalizedScope = String(scope || '').trim();
  if (!pid || !normalizedScope) return {};
  const db = await openDb();
  if (!db) return {};
  const prefix = keyPrefix(pid, normalizedScope);

  return new Promise<Record<string, string>>((resolve) => {
    const result: Record<string, string> = {};
    const tx = db.transaction(STORE_NAME, 'readonly');
    const store = tx.objectStore(STORE_NAME);
    const cursorReq = store.openCursor(IDBKeyRange.bound(prefix, `${prefix}\uffff`));
    cursorReq.onsuccess = () => {
      const cursor = cursorReq.result;
      if (!cursor) return;
      const key = String(cursor.key);
      const componentId = key.slice(prefix.length);
      if (componentId && typeof cursor.value === 'string' && cursor.value.trim()) {
        result[componentId] = cursor.value;
      }
      cursor.continue();
    };
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => resolve({});
    tx.onabort = () => resolve({});
  });
}
