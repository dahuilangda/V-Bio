import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { listProjects } from '../../api/supabaseLite';
import './CommandPalette.css';
import { useAuth } from '../../hooks/useAuth';
import {
  filterCommands,
  groupCommands,
  isPaletteToggleEvent,
  nextPaletteIndex,
  type PaletteCommand,
} from '../../utils/commandRegistry';


const RECENT_CACHE_PREFIX = 'vbio:palette:recent-projects:v2';
const RECENT_CACHE_TTL_MS = 5 * 60 * 1000;

interface CachedRecent {
  at: number;
  projects: Array<{ id: string; name: string; task_type: string }>;
}

function recentCacheKey(userId?: string | null): string {
  return `${RECENT_CACHE_PREFIX}:${String(userId || 'anonymous').trim().toLowerCase() || 'anonymous'}`;
}

function readCachedRecent(userId?: string | null): CachedRecent | null {
  try {
    const raw = window.sessionStorage.getItem(recentCacheKey(userId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as CachedRecent;
    if (!parsed || typeof parsed.at !== 'number' || !Array.isArray(parsed.projects)) return null;
    if (Date.now() - parsed.at > RECENT_CACHE_TTL_MS) return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeCachedRecent(userId: string | null | undefined, projects: Array<{ id: string; name: string; task_type: string }>): void {
  try {
    window.sessionStorage.setItem(recentCacheKey(userId), JSON.stringify({ at: Date.now(), projects } satisfies CachedRecent));
  } catch {
  }
}

export function CommandPalette({ initialOpen = false }: { initialOpen?: boolean }) {
  const navigate = useNavigate();
  const { session } = useAuth();
  const [open, setOpen] = useState(initialOpen);
  const [query, setQuery] = useState('');
  const [activeId, setActiveId] = useState('');
  const [recent, setRecent] = useState<Array<{ id: string; name: string; task_type: string }>>(
    () => (typeof window === 'undefined' ? [] : readCachedRecent(session?.userId)?.projects ?? [])
  );
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing) return;
      if (isPaletteToggleEvent(event)) {
        event.preventDefault();
        setOpen((prev) => !prev);
        return;
      }
      if (event.key === 'Escape' && open) {
        event.preventDefault();
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    window.requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }));
  }, [open]);

  const userId = session?.userId ?? null;
  useEffect(() => {
    setRecent(readCachedRecent(userId)?.projects ?? []);
  }, [userId]);

  useEffect(() => {
    if (!open || recent.length > 0 || !userId) return;
    let cancelled = false;
    void listProjects({ userId, limit: 6 })
      .then((projects) => {
        if (cancelled) return;
        const top = projects.map((project) => ({ id: project.id, name: project.name, task_type: project.task_type }));
        setRecent(top);
        writeCachedRecent(userId, top);
      })
      .catch(() => {
      });
    return () => {
      cancelled = true;
    };
  }, [open, recent.length, userId]);

  const runCommand = useCallback(
    (command: PaletteCommand) => {
      setOpen(false);
      command.run();
    },
    []
  );

  const commands = useMemo<PaletteCommand[]>(() => {
    const statics: PaletteCommand[] = [
      {
        id: 'nav:projects',
        label: 'Projects',
        hint: 'projects home',
        group: 'Navigation',
        order: 10,
        run: () => navigate('/projects'),
      },
      {
        id: 'nav:shares',
        label: 'Shares',
        hint: 'shared projects and tasks',
        group: 'Navigation',
        order: 20,
        run: () => navigate('/shares'),
      },
      {
        id: 'action:new-project',
        label: 'New project',
        hint: 'Start a new project',
        group: 'Actions',
        order: 30,
        run: () => {
          if (window.location.pathname === '/projects') {
            window.dispatchEvent(new CustomEvent('vbio:new-project'));
          } else {
            try {
              window.sessionStorage.setItem('vbio:palette:open-create', '1');
            } catch {
            }
          }
          navigate('/projects');
        },
      },
      {
        id: 'action:open-copilot',
        label: 'Open Copilot',
        hint: 'AI assistant',
        group: 'Actions',
        order: 40,
        run: () => {
          window.dispatchEvent(new CustomEvent('vbio:open-copilot'));
        },
      },
    ];
    const recents: PaletteCommand[] = recent.map((project, index) => ({
      id: `recent:${project.id}`,
      label: project.name,
      hint: 'Recent project',
      group: 'Recent projects',
      order: 100 + index,
      run: () => navigate(`/projects/${project.id}`),
    }));
    return [...statics, ...recents];
  }, [navigate, recent]);

  const filtered = useMemo(() => filterCommands(commands, query), [commands, query]);
  const grouped = useMemo(() => groupCommands(filtered), [filtered]);
  const activeIndex = Math.max(
    0,
    filtered.findIndex((command) => command.id === activeId)
  );
  const activeCommand = filtered[activeIndex];

  useEffect(() => {
    if (!open || !activeCommand) return;
    listRef.current
      ?.querySelector(`[data-command-id="${CSS.escape(activeCommand.id)}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [open, activeCommand]);

  if (!open) {
    return null;
  }

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return;
    const count = filtered.length;
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowUp':
      case 'Home':
      case 'End':
      case 'PageDown':
      case 'PageUp': {
        if (count === 0) return;
        event.preventDefault();
        const next = nextPaletteIndex(count, activeIndex, event.key as Parameters<typeof nextPaletteIndex>[2]);
        setActiveId(filtered[next].id);
        return;
      }
      case 'Enter': {
        if (activeCommand) {
          event.preventDefault();
          runCommand(activeCommand);
        }
        return;
      }
      default:
        return;
    }
  };

  let flatIndex = -1;

  return (
    <div
      className="palette-overlay"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) setOpen(false);
      }}
    >
      <div className="palette-dialog" role="dialog" aria-modal="true" aria-label="Command palette">
        <input
          ref={inputRef}
          className="palette-input"
          type="text"
          value={query}
          placeholder="Search commands, projects…"
          role="combobox"
          aria-expanded
          aria-controls="palette-listbox"
          aria-autocomplete="list"
          aria-activedescendant={activeCommand ? `palette-option-${CSS.escape(activeCommand.id)}` : undefined}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className="palette-list" id="palette-listbox" role="listbox" aria-label="Commands" ref={listRef}>
          {grouped.length === 0 ? (
            <div className="palette-empty">No matching commands</div>
          ) : (
            grouped.map((bucket) => (
              <div key={bucket.group} className="palette-group" role="group" aria-labelledby={undefined}>
                <div className="palette-group-heading" aria-hidden>
                  {bucket.group}
                </div>
                {bucket.commands.map((command) => {
                  flatIndex += 1;
                  const active = command.id === activeCommand?.id;
                  return (
                    <button
                      key={command.id}
                      id={`palette-option-${CSS.escape(command.id)}`}
                      type="button"
                      role="option"
                      aria-selected={active}
                      data-command-id={CSS.escape(command.id)}
                      className={`palette-option${active ? ' active' : ''}`}
                      onMouseEnter={() => setActiveId(command.id)}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => runCommand(command)}
                    >
                      <span className="palette-option-label">{command.label}</span>
                      {command.hint ? <span className="palette-option-hint">{command.hint}</span> : null}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
        <div className="palette-footer" aria-hidden>
          <span>↑↓ Navigate</span>
          <span>↵ Run</span>
          <span>esc Close</span>
        </div>
      </div>
    </div>
  );
}
