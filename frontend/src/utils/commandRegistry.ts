
import { fuzzyScore } from './fuzzyScore';

export interface PaletteCommand {
  id: string;
  label: string;
  hint?: string;
  group: string;
  order: number;
  run: () => void;
}

export function filterCommands(commands: PaletteCommand[], query: string): PaletteCommand[] {
  const trimmed = query.trim();
  if (!trimmed) {
    return [...commands].sort((a, b) => a.order - b.order);
  }
  return commands
    .map((command, index) => ({
      command,
      index,
      score: fuzzyScore(command.label, trimmed, command.hint ? [command.hint] : []),
    }))
    .filter((entry) => entry.score > 0)
    .sort((a, b) => b.score - a.score || a.command.order - b.command.order || a.index - b.index)
    .map((entry) => entry.command);
}

export function groupCommands(commands: PaletteCommand[]): Array<{ group: string; commands: PaletteCommand[] }> {
  const groups: Array<{ group: string; commands: PaletteCommand[] }> = [];
  const byGroup = new Map<string, { group: string; commands: PaletteCommand[] }>();
  for (const command of commands) {
    let bucket = byGroup.get(command.group);
    if (!bucket) {
      bucket = { group: command.group, commands: [] };
      byGroup.set(command.group, bucket);
      groups.push(bucket);
    }
    bucket.commands.push(command);
  }
  return groups;
}

export function nextPaletteIndex(
  count: number,
  current: number,
  key: 'ArrowDown' | 'ArrowUp' | 'Home' | 'End' | 'PageDown' | 'PageUp'
): number {
  if (count <= 0) return 0;
  const clamped = Math.min(Math.max(current, 0), count - 1);
  switch (key) {
    case 'ArrowDown':
      return (clamped + 1) % count;
    case 'ArrowUp':
      return (clamped - 1 + count) % count;
    case 'Home':
      return 0;
    case 'End':
      return count - 1;
    case 'PageDown':
      return Math.min(count - 1, clamped + 6);
    case 'PageUp':
      return Math.max(0, clamped - 6);
  }
}

export function isPaletteToggleEvent(event: KeyboardEvent): boolean {
  if (event.key !== 'k' && event.key !== 'K') return false;
  return event.metaKey || event.ctrlKey;
}
