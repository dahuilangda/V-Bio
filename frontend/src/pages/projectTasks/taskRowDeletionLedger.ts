import type { ProjectTask } from '../../types/models';

export class TaskRowDeletionLedger {
  private readonly deletedRowIds = new Set<string>();

  markDeleted(taskRowId: string): void {
    const rowId = String(taskRowId || '').trim();
    if (rowId) this.deletedRowIds.add(rowId);
  }

  isDeleted(taskRowId: string): boolean {
    return this.deletedRowIds.has(String(taskRowId || '').trim());
  }

  apply(rows: ProjectTask[]): ProjectTask[] {
    if (this.deletedRowIds.size === 0) return rows;
    return rows.filter((row) => !this.deletedRowIds.has(String(row?.id || '').trim()));
  }

  reset(): void {
    this.deletedRowIds.clear();
  }
}
