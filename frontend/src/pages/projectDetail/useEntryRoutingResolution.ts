import { useEffect, useState } from 'react';
import type { NavigateFunction } from 'react-router-dom';

interface EntryRoutingResolutionOptions {
  projectId: string;
  hasExplicitWorkspaceQuery: boolean;
  navigate: NavigateFunction;
}

export function useEntryRoutingResolution(options: EntryRoutingResolutionOptions): boolean {
  const { projectId, hasExplicitWorkspaceQuery, navigate } = options;
  const [entryRoutingResolved, setEntryRoutingResolved] = useState(false);

  useEffect(() => {
    const normalizedProjectId = String(projectId || '').trim();
    if (!normalizedProjectId || hasExplicitWorkspaceQuery) {
      setEntryRoutingResolved(true);
      return;
    }
    navigate(`/projects/${normalizedProjectId}/tasks`, { replace: true });
  }, [projectId, hasExplicitWorkspaceQuery, navigate]);

  return entryRoutingResolved;
}
