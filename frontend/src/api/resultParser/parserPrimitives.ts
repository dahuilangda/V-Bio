import { asRecordArray, asString } from '../../pages/projectTasks/recordReaders';
import { readObjectPath } from '../../utils/recordReaders';


export function getBaseName(path: string): string {
  const parts = path.split('/');
  return parts[parts.length - 1] || path;
}

export function readFirstObjectArrayPath(payload: Record<string, unknown>, paths: string[]): Array<Record<string, unknown>> {
  for (const path of paths) {
    const rows = asRecordArray(readObjectPath(payload, path));
    if (rows.length > 0) return rows;
  }
  return [];
}

export function firstNonEmptyTextByKeys(row: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const text = asString(row[key]).trim();
    if (text) return text;
  }
  return '';
}
