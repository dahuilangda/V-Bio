import { FormEvent, lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Activity,
  Atom,
  Beaker,
  Calendar,
  Clock3,
  Dna,
  ExternalLink,
  Filter,
  FlaskConical,
  FolderOpen,
  FolderPlus,
  Hash,
  LoaderCircle,
  Plus,
  RefreshCcw,
  RotateCcw,
  ScanSearch,
  Search,
  Share2,
  SlidersHorizontal,
  Square,
  Trash2,
  X
} from 'lucide-react';
import { Field } from '../components/common/Field';
import { readStoredCopilotOpen, writeStoredCopilotOpen } from '../components/copilot/copilotSessionState';
import { useOverlayHost } from '../components/ui/OverlayContext';
import { SkeletonRows } from '../components/ui/Pending';
import { useModalDialog } from '../components/ui/useModalDialog';
import { useAuth } from '../hooks/useAuth';
import { useCopilotAvailability } from '../hooks/useCopilotAvailability';
import { useProjects } from '../hooks/useProjects';
import type { CopilotPlanAction, Project, TaskState } from '../types/models';
import { canDeleteProject, canEditProject as canEditProjectAccess, canManageProjectShares } from '../utils/accessControl';
import { isOneOf, readCopilotNumber, readCopilotText } from '../utils/copilotPayload';
import { formatDateTime } from '../utils/date';
import { getWorkflowDefinition, type WorkflowKey, WORKFLOWS } from '../utils/workflows';
import { backendLabel, TASK_STATE_FILTER_OPTIONS } from './projectTasks/taskPresentation';

const ProjectCopilotModal = lazy(() => import('../components/copilot/ProjectCopilotModal').then((m) => ({ default: m.ProjectCopilotModal })));
const SharingModal = lazy(() => import('../components/project/SharingModal').then((m) => ({ default: m.SharingModal })));

const workflowIconMap: Record<WorkflowKey, JSX.Element> = {
  prediction: <Dna size={16} />,
  virtual_screening: <ScanSearch size={16} />,
  peptide_design: <Atom size={16} />,
  lead_optimization: <FlaskConical size={16} />,
  affinity: <Beaker size={16} />
};

type ProjectActivityFilter = 'all' | 'active' | 'completed' | 'failed' | 'no_tasks';
type ProjectSortBy = 'updated_desc' | 'updated_asc' | 'created_desc' | 'created_asc' | 'name_asc' | 'name_desc';
type UpdatedWithinDaysOption = 'all' | '1' | '7' | '30' | '90';
type MinTaskCountOption = 'all' | '1' | '3' | '5' | '10';

const PROJECTS_PAGE_FILTERS_STORAGE_KEY = 'vbio:projects-page-filters:v1';
const PROJECT_SORT_OPTIONS: ProjectSortBy[] = ['updated_desc', 'updated_asc', 'created_desc', 'created_asc', 'name_asc', 'name_desc'];
const UPDATED_WITHIN_DAYS_OPTIONS: UpdatedWithinDaysOption[] = ['all', '1', '7', '30', '90'];
const MIN_TASK_COUNT_OPTIONS: MinTaskCountOption[] = ['all', '1', '3', '5', '10'];
const PROJECTS_PAGE_SIZE_OPTIONS = [8, 12, 20, 50];
const PROJECT_TYPE_FILTER_OPTIONS = ['all', 'prediction', 'virtual_screening', 'affinity', 'peptide_design', 'lead_optimization'] as const;
const PROJECT_ACTIVITY_FILTER_OPTIONS = ['all', 'active', 'completed', 'failed', 'no_tasks'] as const;

function summarizeProjectTaskStates(rows: Project[]): Record<string, number> {
  return rows.reduce<Record<string, number>>((acc, project) => {
    const counts = project.task_counts || { total: 0, queued: 0, running: 0, success: 0, failure: 0, other: 0 };
    acc.QUEUED = (acc.QUEUED || 0) + counts.queued;
    acc.RUNNING = (acc.RUNNING || 0) + counts.running;
    acc.SUCCESS = (acc.SUCCESS || 0) + counts.success;
    acc.FAILURE = (acc.FAILURE || 0) + counts.failure;
    acc.OTHER = (acc.OTHER || 0) + counts.other;
    return acc;
  }, {});
}

// Count projects by a string field (task_type / backend), from the FULL set rather
// than the visible window, so portfolio questions answer correctly.
function countProjectsByField(rows: Project[], field: 'task_type' | 'backend'): Record<string, number> {
  return rows.reduce<Record<string, number>>((acc, project) => {
    const value = (project[field] || '').trim();
    if (!value) return acc;
    acc[value] = (acc[value] || 0) + 1;
    return acc;
  }, {});
}

export function ProjectsPage() {
  const navigate = useNavigate();
  const { session } = useAuth();
  const copilotAvailable = useCopilotAvailability();
  const { projects, loading, error, search, setSearch, createProject, patchProject, cancelProjectRuntimeTasks, softDeleteProject, load } =
    useProjects(session);

  const [showCreate, setShowCreate] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editingProjectNameId, setEditingProjectNameId] = useState<string | null>(null);
  const [editingProjectNameValue, setEditingProjectNameValue] = useState('');
  const [savingProjectNameId, setSavingProjectNameId] = useState<string | null>(null);
  const savingProjectNameIdRef = useRef<string | null>(null);
  const [renameValidationError, setRenameValidationError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [workflow, setWorkflow] = useState<WorkflowKey>('prediction');
  const [typeFilter, setTypeFilter] = useState<'all' | WorkflowKey>('all');
  const [stateFilter, setStateFilter] = useState<'all' | TaskState>('all');
  const [sortBy, setSortBy] = useState<ProjectSortBy>('created_desc');
  const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
  const [backendFilter, setBackendFilter] = useState<'all' | string>('all');
  const [activityFilter, setActivityFilter] = useState<ProjectActivityFilter>('all');
  const [updatedWithinDays, setUpdatedWithinDays] = useState<UpdatedWithinDaysOption>('all');
  const [minTaskCount, setMinTaskCount] = useState<MinTaskCountOption>('all');
  const [pageSize, setPageSize] = useState<number>(12);
  const [page, setPage] = useState<number>(1);
  const [hydratedStorageKey, setHydratedStorageKey] = useState<string | null>(null);
  const [sharedProject, setSharedProject] = useState<Project | null>(null);
  const [cancellingProjectId, setCancellingProjectId] = useState<string | null>(null);
  const [deletingProjectId, setDeletingProjectId] = useState<string | null>(null);
  const [copilotOpen, setCopilotOpen] = useState(() => readStoredCopilotOpen({ contextType: 'project_list', userId: session?.userId || null }));
  useEffect(() => {
    writeStoredCopilotOpen({ contextType: 'project_list', userId: session?.userId || null }, copilotOpen);
  }, [copilotOpen, session?.userId]);
  const projectsFiltersStorageKey = useMemo(() => {
    const sessionIdentity =
      String(session?.userId || '').trim() ||
      String(session?.username || '').trim().toLowerCase() ||
      '__anonymous__';
    return `${PROJECTS_PAGE_FILTERS_STORAGE_KEY}:${sessionIdentity}`;
  }, [session?.userId, session?.username]);
  const hasActiveRuntime = useMemo(
    () =>
      projects.some((item) => {
        const counts = item.task_counts;
        return counts.queued > 0 || counts.running > 0 || item.task_state === 'QUEUED' || item.task_state === 'RUNNING';
      }),
    [projects]
  );
  const backendOptions = useMemo(
    () =>
      Array.from(
        new Set(
          projects
            .map((project) => String(project.backend || '').trim().toLowerCase())
            .filter(Boolean)
        )
      ).sort((a, b) => a.localeCompare(b)),
    [projects]
  );
  const advancedFilterCount = useMemo(() => {
    let count = 0;
    if (backendFilter !== 'all') count += 1;
    if (activityFilter !== 'all') count += 1;
    if (updatedWithinDays !== 'all') count += 1;
    if (minTaskCount !== 'all') count += 1;
    return count;
  }, [backendFilter, activityFilter, updatedWithinDays, minTaskCount]);
  const clearAdvancedFilters = () => {
    setBackendFilter('all');
    setActivityFilter('all');
    setUpdatedWithinDays('all');
    setMinTaskCount('all');
  };

  useEffect(() => {
    let nextSearch = '';
    let nextTypeFilter: 'all' | WorkflowKey = 'all';
    let nextStateFilter: 'all' | TaskState = 'all';
    let nextSortBy: ProjectSortBy = 'created_desc';
    let nextShowAdvancedFilters = false;
    let nextBackendFilter: 'all' | string = 'all';
    let nextActivityFilter: ProjectActivityFilter = 'all';
    let nextUpdatedWithinDays: UpdatedWithinDaysOption = 'all';
    let nextMinTaskCount: MinTaskCountOption = 'all';
    let nextPageSize = 12;

    try {
      const raw = window.localStorage.getItem(projectsFiltersStorageKey);
      if (raw) {
        const saved = JSON.parse(raw) as Record<string, unknown>;
        const workflowKeys = new Set<WorkflowKey>(WORKFLOWS.map((item) => item.key));
        if (typeof saved.search === 'string') nextSearch = saved.search;
        if (typeof saved.typeFilter === 'string' && (saved.typeFilter === 'all' || workflowKeys.has(saved.typeFilter as WorkflowKey))) {
          nextTypeFilter = saved.typeFilter as 'all' | WorkflowKey;
        }
        if (typeof saved.stateFilter === 'string' && isOneOf(saved.stateFilter, TASK_STATE_FILTER_OPTIONS)) {
          nextStateFilter = saved.stateFilter;
        }
        if (typeof saved.sortBy === 'string' && PROJECT_SORT_OPTIONS.includes(saved.sortBy as ProjectSortBy)) {
          nextSortBy = saved.sortBy as ProjectSortBy;
        }
        if (typeof saved.showAdvancedFilters === 'boolean') {
          nextShowAdvancedFilters = saved.showAdvancedFilters;
        }
        if (typeof saved.backendFilter === 'string' && saved.backendFilter.trim()) {
          nextBackendFilter = saved.backendFilter.trim().toLowerCase();
        }
        if (typeof saved.activityFilter === 'string' && isOneOf(saved.activityFilter, PROJECT_ACTIVITY_FILTER_OPTIONS)) {
          nextActivityFilter = saved.activityFilter;
        }
        if (typeof saved.updatedWithinDays === 'string' && UPDATED_WITHIN_DAYS_OPTIONS.includes(saved.updatedWithinDays as UpdatedWithinDaysOption)) {
          nextUpdatedWithinDays = saved.updatedWithinDays as UpdatedWithinDaysOption;
        }
        if (typeof saved.minTaskCount === 'string' && MIN_TASK_COUNT_OPTIONS.includes(saved.minTaskCount as MinTaskCountOption)) {
          nextMinTaskCount = saved.minTaskCount as MinTaskCountOption;
        }
        if (typeof saved.pageSize === 'number' && PROJECTS_PAGE_SIZE_OPTIONS.includes(saved.pageSize)) {
          nextPageSize = saved.pageSize;
        }
      }
    } catch {
      // ignore malformed storage
    }

    setSearch(nextSearch);
    setTypeFilter(nextTypeFilter);
    setStateFilter(nextStateFilter);
    setSortBy(nextSortBy);
    setShowAdvancedFilters(nextShowAdvancedFilters);
    setBackendFilter(nextBackendFilter);
    setActivityFilter(nextActivityFilter);
    setUpdatedWithinDays(nextUpdatedWithinDays);
    setMinTaskCount(nextMinTaskCount);
    setPageSize(nextPageSize);
    setHydratedStorageKey(projectsFiltersStorageKey);
  }, [projectsFiltersStorageKey, setSearch]);

  useEffect(() => {
    if (hydratedStorageKey !== projectsFiltersStorageKey) return;
    const timer = window.setTimeout(() => {
      const snapshot = {
        search,
        typeFilter,
        stateFilter,
        sortBy,
        showAdvancedFilters,
        backendFilter,
        activityFilter,
        updatedWithinDays,
        minTaskCount,
        pageSize
      };
      try {
        window.localStorage.setItem(projectsFiltersStorageKey, JSON.stringify(snapshot));
      } catch {
        void 0;
      }
    }, 250);
    return () => window.clearTimeout(timer);
  }, [
    projectsFiltersStorageKey,
    hydratedStorageKey,
    search,
    typeFilter,
    stateFilter,
    sortBy,
    showAdvancedFilters,
    backendFilter,
    activityFilter,
    updatedWithinDays,
    minTaskCount,
    pageSize
  ]);

  const countText = useMemo(() => `${projects.length} ${projects.length === 1 ? 'project' : 'projects'}`, [projects.length]);
  const filteredProjects = useMemo(() => {
    const query = search.trim().toLowerCase();
    const updatedWindowMs = updatedWithinDays === 'all' ? null : Number(updatedWithinDays) * 24 * 60 * 60 * 1000;
    const updatedCutoff = updatedWindowMs === null ? null : Date.now() - updatedWindowMs;
    const filtered = projects.filter((project) => {
      const workflowDef = getWorkflowDefinition(project.task_type);
      const counts = project.task_counts;
      const backendValue = String(project.backend || '').trim().toLowerCase();
      const hasActiveRuntime = counts.queued > 0 || counts.running > 0;
      if (typeFilter !== 'all' && workflowDef.key !== typeFilter) return false;
      if (stateFilter !== 'all') {
        if (stateFilter === 'RUNNING' && counts.running <= 0) return false;
        if (stateFilter === 'SUCCESS' && counts.success <= 0) return false;
        if (stateFilter === 'FAILURE' && counts.failure <= 0) return false;
        if (stateFilter === 'QUEUED' && counts.queued <= 0) return false;
        if (stateFilter === 'DRAFT' && String(project.task_state || '').trim().toUpperCase() !== 'DRAFT') return false;
        if (stateFilter === 'REVOKED' && String(project.task_state || '').trim().toUpperCase() !== 'REVOKED') return false;
      }
      if (backendFilter !== 'all' && backendValue !== backendFilter) return false;
      if (activityFilter === 'active' && !hasActiveRuntime) return false;
      if (activityFilter === 'completed' && (counts.success <= 0 || hasActiveRuntime)) return false;
      if (activityFilter === 'failed' && counts.failure <= 0) return false;
      if (activityFilter === 'no_tasks' && counts.total > 0) return false;
      if (minTaskCount !== 'all' && counts.total < Number(minTaskCount)) return false;
      if (updatedCutoff !== null) {
        const updatedTs = new Date(project.updated_at).getTime();
        if (!Number.isFinite(updatedTs) || updatedTs < updatedCutoff) return false;
      }
      if (!query) return true;
      const haystack = [
        project.name,
        project.summary,
        workflowDef.title,
        workflowDef.shortTitle,
        project.task_state,
        project.task_id,
        project.status_text,
        `run ${counts.running}`,
        `success ${counts.success}`,
        `failure ${counts.failure}`,
        `queued ${counts.queued}`,
        `other ${counts.other}`,
        `total ${counts.total}`,
        backendLabel(backendValue)
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(query);
    });

    const sortByDate = (a: string, b: string, desc: boolean) => {
      const delta = new Date(a).getTime() - new Date(b).getTime();
      return desc ? -delta : delta;
    };

    filtered.sort((a, b) => {
      if (sortBy === 'updated_desc') return sortByDate(a.updated_at, b.updated_at, true);
      if (sortBy === 'updated_asc') return sortByDate(a.updated_at, b.updated_at, false);
      if (sortBy === 'created_desc') return sortByDate(a.created_at, b.created_at, true);
      if (sortBy === 'created_asc') return sortByDate(a.created_at, b.created_at, false);
      if (sortBy === 'name_asc') return a.name.localeCompare(b.name);
      return b.name.localeCompare(a.name);
    });

    return filtered;
  }, [projects, search, typeFilter, stateFilter, sortBy, backendFilter, activityFilter, updatedWithinDays, minTaskCount]);

  const totalPages = useMemo(() => Math.max(1, Math.ceil(filteredProjects.length / pageSize)), [filteredProjects.length, pageSize]);
  const currentPage = Math.min(page, totalPages);
  const jumpToPage = (rawValue: string) => {
    const parsed = Number(rawValue);
    if (!Number.isFinite(parsed)) return;
    setPage(Math.min(totalPages, Math.max(1, Math.floor(parsed))));
  };
  const pagedProjects = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredProjects.slice(start, start + pageSize);
  }, [filteredProjects, currentPage, pageSize]);

  const applyProjectCopilotAction = async (action: CopilotPlanAction) => {
    if (action.id === 'projects:create') {
      // create from the plan and navigate to its task list; workflow falls back
      // from the action arguments to the payload workflowKey, then prediction
      const argWorkflow = String(action.arguments?.workflow || '').trim();
      const payloadWorkflow = String(action.payload?.workflowKey || '').trim();
      const rawWorkflowKey = argWorkflow || payloadWorkflow;
      const workflowKey: WorkflowKey = WORKFLOWS.some((item) => item.key === rawWorkflowKey)
        ? (rawWorkflowKey as WorkflowKey)
        : 'prediction';
      const rawName = String(action.payload?.name || '').trim();
      const info = getWorkflowDefinition(workflowKey);
      const now = new Date();
      const stamp = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
      const name = rawName || `${info.shortTitle} ${stamp}`;
      const created = await createProject({
        name,
        summary: '',
        taskType: workflowKey,
        useMsa: false,
        proteinSequence: '',
        ligandSmiles: ''
      });
      if (!created?.id) {
        throw new Error('Project was created, but the server didn\'t return its ID. Refresh the list.');
      }
      navigate(`/projects/${created.id}`);
      return `Project "${name}" created. You are now in the project task list.`;
    }
    if (action.id === 'projects:open') {
      const projectId = String(action.payload?.projectId || '').trim();
      const target = projects.find((p) => p.id === projectId);
      if (!target) throw new Error('Could not find the project referenced by Copilot.');
      navigate(`/projects/${target.id}`);
      return;
    }
    if (action.id === 'projects:rename') {
      const projectId = String(action.payload?.projectId || '').trim();
      const newName = String(action.payload?.projectName || '').trim();
      if (!projectId) throw new Error('No project ID was provided.');
      if (!newName) throw new Error('No new project name was provided.');
      await patchProject(projectId, { name: newName });
      return;
    }
    if (action.id === 'projects:cancel_active') {
      const projectId = String(action.payload?.projectId || '').trim();
      const target = projects.find((p) => p.id === projectId);
      if (!target) throw new Error('Could not find the project referenced by Copilot.');
      await cancelProjectRuntimeTasks(projectId);
      return;
    }
    if (action.id === 'projects:delete') {
      const projectId = String(action.payload?.projectId || '').trim();
      const target = projects.find((p) => p.id === projectId);
      if (!target) throw new Error('Could not find the project referenced by Copilot.');
      const canRemove = canDeleteProject(target, session?.userId || null);
      if (!canRemove) throw new Error('Only the owner can delete this project.');
      await softDeleteProject(projectId);
      return;
    }
    if (action.id === 'projects:clear_filters') {
      setSearch('');
      setTypeFilter('all');
      setStateFilter('all');
      setSortBy('updated_desc');
      clearAdvancedFilters();
      setShowAdvancedFilters(false);
      return;
    }
    if (action.id === 'projects:update_view') {
      const payload = action.payload || {};
      const searchPatch = typeof payload.search === 'string' ? payload.search : null;
      if (searchPatch !== null) setSearch(searchPatch);

      const typePatch = readCopilotText(payload.typeFilter);
      if (isOneOf(typePatch, PROJECT_TYPE_FILTER_OPTIONS)) setTypeFilter(typePatch);

      const statePatch = readCopilotText(payload.stateFilter);
      if (isOneOf(statePatch, TASK_STATE_FILTER_OPTIONS)) setStateFilter(statePatch);

      const sortPatch = readCopilotText(payload.sortBy);
      if (PROJECT_SORT_OPTIONS.includes(sortPatch as ProjectSortBy)) setSortBy(sortPatch as ProjectSortBy);

      const backendPatch = readCopilotText(payload.backendFilter).toLowerCase();
      if (backendPatch === 'all') {
        setBackendFilter('all');
      } else if (backendPatch && backendOptions.includes(backendPatch)) {
        setBackendFilter(backendPatch);
      }

      let advancedUpdated = false;
      const activityPatch = readCopilotText(payload.activityFilter);
      if (isOneOf(activityPatch, PROJECT_ACTIVITY_FILTER_OPTIONS)) {
        setActivityFilter(activityPatch);
        advancedUpdated = true;
      }

      const updatedPatch = readCopilotText(payload.updatedWithinDays);
      if (UPDATED_WITHIN_DAYS_OPTIONS.includes(updatedPatch as UpdatedWithinDaysOption)) {
        setUpdatedWithinDays(updatedPatch as UpdatedWithinDaysOption);
        advancedUpdated = true;
      }

      const minTaskPatch = readCopilotText(payload.minTaskCount);
      if (MIN_TASK_COUNT_OPTIONS.includes(minTaskPatch as MinTaskCountOption)) {
        setMinTaskCount(minTaskPatch as MinTaskCountOption);
        advancedUpdated = true;
      }

      const pageSizePatch = readCopilotNumber(payload.pageSize);
      if (pageSizePatch !== null && PROJECTS_PAGE_SIZE_OPTIONS.includes(pageSizePatch)) setPageSize(pageSizePatch);

      if (advancedUpdated || (backendPatch && backendPatch !== 'all')) setShowAdvancedFilters(true);
      return;
    }
    setShowAdvancedFilters(true);
    if (action.id === 'projects:failed') {
      setActivityFilter('failed');
      setStateFilter('all');
    } else if (action.id === 'projects:active') {
      setActivityFilter('active');
      setStateFilter('all');
    } else if (action.id === 'projects:workflow_prediction') {
      setTypeFilter('prediction');
    } else if (action.id === 'projects:workflow_virtual_screening') {
      setTypeFilter('virtual_screening');
    } else if (action.id === 'projects:workflow_affinity') {
      setTypeFilter('affinity');
    } else if (action.id === 'projects:workflow_peptide_design') {
      setTypeFilter('peptide_design');
    } else if (action.id === 'projects:workflow_lead_optimization') {
      setTypeFilter('lead_optimization');
    } else if (action.id === 'projects:updated_desc') {
      setSortBy('updated_desc');
    } else if (action.id === 'projects:updated_asc') {
      setSortBy('updated_asc');
    } else if (action.id === 'projects:backend_boltz') {
      setBackendFilter('boltz');
    }
  };

  // Render-time adjustment (not effects): reset to page 1 on filter change,
  // clamp when the filtered total shrinks.
  // https://react.dev/learn/you-might-not-need-an-effect#adjusting-some-state-when-a-prop-changes
  const filtersSignature = `${search}\u001f${typeFilter}\u001f${stateFilter}\u001f${sortBy}\u001f${pageSize}\u001f${backendFilter}\u001f${activityFilter}\u001f${updatedWithinDays}\u001f${minTaskCount}`;
  const [prevFiltersSignature, setPrevFiltersSignature] = useState(filtersSignature);
  if (filtersSignature !== prevFiltersSignature) {
    setPrevFiltersSignature(filtersSignature);
    setPage(1);
  }
  const [prevTotalPages, setPrevTotalPages] = useState(totalPages);
  if (totalPages !== prevTotalPages) {
    setPrevTotalPages(totalPages);
    if (page > totalPages) setPage(totalPages);
  }

  useEffect(() => {
    const onFocus = () => {
      void load({ silent: true, preferBackendStatus: true });
    };
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        void load({ silent: true, preferBackendStatus: true });
      }
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [load]);

  useEffect(() => {
    if (!hasActiveRuntime) {
      const idleTimer = window.setInterval(() => {
        if (document.visibilityState === 'hidden') return;
        void load({ silent: true, preferBackendStatus: true });
      }, 60000);
      return () => window.clearInterval(idleTimer);
    }
    let ticks = 0;
    const timer = window.setInterval(() => {
      // hidden tabs skip the tick; the visibilitychange handler refreshes on return
      if (document.visibilityState === 'hidden') return;
      ticks += 1;
      if (ticks % 6 === 0) {
        void load({ silent: true, preferBackendStatus: true });
      } else {
        void load({ silent: true, statusOnly: true, preferBackendStatus: true });
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [hasActiveRuntime, load]);

  // announce the dialog to the overlay coordinator so the Copilot panel collapses
  // out of the way. No-op when no provider is mounted.
  const registerOverlay = useOverlayHost();
  useEffect(() => {
    if (!showCreate) return;
    return registerOverlay('projects:create-dialog', 'dialog');
  }, [showCreate, registerOverlay]);

  // WAI-ARIA dialog behaviour (Escape / focus management / containment).
  const createDialogProps = useModalDialog(showCreate, () => {
    setShowCreate(false);
    setCreateError(null);
  });

  // ⌘K palette handoff: a one-shot sessionStorage flag opens the create dialog once
  useEffect(() => {
    try {
      if (window.sessionStorage.getItem('vbio:palette:open-create') !== '1') return;
      window.sessionStorage.removeItem('vbio:palette:open-create');
    } catch {
      return;
    }
    openCreateModalRef.current?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openCreateModalRef = useRef<((workflowKey?: WorkflowKey) => void) | null>(null);
  const openCreateModal = (workflowKey?: WorkflowKey) => {
    // default to prediction only when the caller implies no workflow
    setWorkflow(workflowKey ?? 'prediction');
    setCreateError(null);
    setShowCreate(true);
  };
  openCreateModalRef.current = openCreateModal;

  const fallbackName = () => {
    const info = getWorkflowDefinition(workflow);
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    const hh = String(now.getHours()).padStart(2, '0');
    const mm = String(now.getMinutes()).padStart(2, '0');
    return `${info.shortTitle} ${y}-${m}-${d} ${hh}:${mm}`;
  };

  const onCreate = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setCreateError(null);
    const form = new FormData(e.currentTarget);

    const name = String(form.get('name') || '').trim() || fallbackName();
    const summary = String(form.get('summary') || '').trim();

    setSaving(true);
    try {
      const created = await createProject({
        name,
        summary,
        taskType: workflow,
        useMsa: false,
        proteinSequence: '',
        ligandSmiles: ''
      });
      if (!created?.id) {
        throw new Error('Project was created, but the server didn\'t return its ID. Refresh the list.');
      }
      setShowCreate(false);
      navigate(`/projects/${created.id}/tasks`);
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : 'Failed to create project.');
    } finally {
      setSaving(false);
    }
  };

  const beginProjectNameEdit = (projectId: string, displayName: string) => {
    if (savingProjectNameId || savingProjectNameIdRef.current) return;
    setEditingProjectNameId(projectId);
    setEditingProjectNameValue(displayName);
    setRenameValidationError(null);
    setActionError(null);
  };

  const cancelProjectNameEdit = () => {
    if (savingProjectNameId || savingProjectNameIdRef.current) return;
    setEditingProjectNameId(null);
    setEditingProjectNameValue('');
    setRenameValidationError(null);
  };

  const saveProjectNameEdit = async (projectId: string, currentName: string) => {
    if (editingProjectNameId !== projectId) return;
    if (savingProjectNameId || savingProjectNameIdRef.current) return;
    const normalizedName = editingProjectNameValue.trim();
    if (!normalizedName) {
      setRenameValidationError('Enter a project name.');
      return;
    }
    if (normalizedName === currentName.trim()) {
      setEditingProjectNameId(null);
      setEditingProjectNameValue('');
      setRenameValidationError(null);
      return;
    }
    savingProjectNameIdRef.current = projectId;
    setSavingProjectNameId(projectId);
    setRenameValidationError(null);
    setActionError(null);
    try {
      await patchProject(projectId, { name: normalizedName });
      setEditingProjectNameId(null);
      setEditingProjectNameValue('');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to update project name.');
    } finally {
      savingProjectNameIdRef.current = null;
      setSavingProjectNameId(null);
    }
  };

  const cancelProjectRuns = async (project: Project) => {
    if (cancellingProjectId) return;
    const projectName = String(project.name || '').trim() || `Project ${String(project.id || '').slice(0, 8)}`;
    if (!window.confirm(`Stop all running and queued tasks in "${projectName}"?`)) return;
    setCancellingProjectId(project.id);
    setActionError(null);
    try {
      await cancelProjectRuntimeTasks(project.id);
    } catch {
      void 0;
    } finally {
      setCancellingProjectId(null);
    }
  };

  const handleDeleteProject = (projectId: string) => {
    if (deletingProjectId) return;
    setDeletingProjectId(projectId);
    setActionError(null);
    softDeleteProject(projectId).catch((err) => {
      setActionError(err instanceof Error ? err.message : 'Failed to delete project.');
    }).finally(() => {
      setDeletingProjectId(null);
    });
  };

  return (
    <div className="page-grid">
      <section className="page-header">
        <div>
          <h1>Projects</h1>
          <p className="muted">
            {session?.name} · {countText}
          </p>
        </div>
        <div className="row gap-8">
          <button type="button" className="btn btn-primary" onClick={() => openCreateModal()}>
            <Plus size={16} />
            New Project
          </button>
        </div>
      </section>

      <section className="panel">
        <div className="toolbar project-toolbar">
          <div className="project-toolbar-filters">
            <div className="project-filter-field project-filter-field-search">
              <div className="input-wrap search-input">
                <Search size={16} />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search projects…"
                />
              </div>
            </div>
            <label className="project-filter-field">
              <Filter size={14} />
              <select
                className="project-filter-select"
                value={typeFilter}
                onChange={(e) => setTypeFilter(e.target.value as 'all' | WorkflowKey)}
                aria-label="Filter by workflow type"
              >
                <option value="all">All Types</option>
                {WORKFLOWS.map((item) => (
                  <option key={`filter-type-${item.key}`} value={item.key}>
                    {item.shortTitle}
                  </option>
                ))}
              </select>
            </label>
            <label className="project-filter-field">
              <Activity size={14} />
              <select
                className="project-filter-select"
                value={stateFilter}
                onChange={(e) => setStateFilter(e.target.value as 'all' | TaskState)}
                aria-label="Filter by task state"
              >
                <option value="all">All States</option>
                <option value="DRAFT">Draft</option>
                <option value="QUEUED">Queued</option>
                <option value="RUNNING">Running</option>
                <option value="SUCCESS">Success</option>
                <option value="FAILURE">Failure</option>
                <option value="REVOKED">Revoked</option>
              </select>
            </label>
            <label className="project-filter-field">
              <SlidersHorizontal size={14} />
              <select
                className="project-filter-select"
                value={sortBy}
                onChange={(e) =>
                  setSortBy(e.target.value as ProjectSortBy)
                }
                aria-label="Sort projects"
              >
                <option value="updated_desc">Updated: Newest</option>
                <option value="updated_asc">Updated: Oldest</option>
                <option value="created_desc">Created: Newest</option>
                <option value="created_asc">Created: Oldest</option>
                <option value="name_asc">Name: A-Z</option>
                <option value="name_desc">Name: Z-A</option>
              </select>
            </label>
          </div>
          <div className="project-toolbar-meta project-toolbar-meta-rich">
            <span className="muted small">{filteredProjects.length} matched</span>
            <button
              type="button"
              className={`btn btn-ghost btn-compact advanced-filter-toggle ${showAdvancedFilters ? 'active' : ''}`}
              onClick={() => setShowAdvancedFilters((prev) => !prev)}
              title="Toggle advanced filters"
              aria-label="Toggle advanced filters"
            >
              <SlidersHorizontal size={14} />
              Advanced
              {advancedFilterCount > 0 && <span className="advanced-filter-badge">{advancedFilterCount}</span>}
            </button>
          </div>
        </div>
        {showAdvancedFilters && (
          <div className="advanced-filter-panel">
            <div className="advanced-filter-grid">
              <label className="advanced-filter-field">
                <span>Engine</span>
                <select value={backendFilter} onChange={(e) => setBackendFilter(e.target.value)} aria-label="Advanced filter engine">
                  <option value="all">All engines</option>
                  {backendOptions.map((value) => (
                    <option key={`advanced-backend-${value}`} value={value}>
                      {backendLabel(value)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="advanced-filter-field">
                <span>Activity</span>
                <select
                  value={activityFilter}
                  onChange={(e) => setActivityFilter(e.target.value as ProjectActivityFilter)}
                  aria-label="Advanced filter activity"
                >
                  <option value="all">All projects</option>
                  <option value="active">Has queued/running tasks</option>
                  <option value="completed">Has success and no runtime</option>
                  <option value="failed">Has failed tasks</option>
                  <option value="no_tasks">No task records</option>
                </select>
              </label>
              <label className="advanced-filter-field">
                <span>Updated</span>
                <select
                  value={updatedWithinDays}
                  onChange={(e) => setUpdatedWithinDays(e.target.value as UpdatedWithinDaysOption)}
                  aria-label="Advanced filter updated window"
                >
                  <option value="all">Any time</option>
                  <option value="1">Last 24 hours</option>
                  <option value="7">Last 7 days</option>
                  <option value="30">Last 30 days</option>
                  <option value="90">Last 90 days</option>
                </select>
              </label>
              <label className="advanced-filter-field">
                <span>Min tasks</span>
                <select
                  value={minTaskCount}
                  onChange={(e) => setMinTaskCount(e.target.value as MinTaskCountOption)}
                  aria-label="Advanced filter minimum task count"
                >
                  <option value="all">No minimum</option>
                  <option value="1">At least 1</option>
                  <option value="3">At least 3</option>
                  <option value="5">At least 5</option>
                  <option value="10">At least 10</option>
                </select>
              </label>
            </div>
            <div className="advanced-filter-actions">
              <button
                type="button"
                className="btn btn-ghost btn-compact"
                onClick={clearAdvancedFilters}
                disabled={advancedFilterCount === 0}
              >
                <RefreshCcw size={14} />
                Reset Advanced
              </button>
            </div>
          </div>
        )}

        {error && (
          <div className="alert error" role="alert">
            <span>{error}</span>
            <button type="button" className="btn btn-ghost btn-compact" onClick={() => void load()}>
              <RotateCcw size={13} /> Retry
            </button>
          </div>
        )}
        {actionError && (
          <div className="alert error" role="alert">
            <span>{actionError}</span>
            <button type="button" className="btn btn-ghost btn-compact" onClick={() => setActionError(null)}>
              <X size={13} /> Dismiss
            </button>
          </div>
        )}

        {loading && projects.length === 0 ? (
          <SkeletonRows rows={6} />
        ) : filteredProjects.length === 0 ? (
          <div className="empty-state">
            <FolderPlus size={20} aria-hidden="true" />
            {projects.length === 0 ? (
              <>
                <span>No projects yet.</span>
                <button type="button" className="btn btn-primary btn-compact" onClick={() => setShowCreate(true)}>
                  <FolderPlus size={14} /> New project
                </button>
              </>
            ) : (
              <span>No projects match current filters.</span>
            )}
          </div>
        ) : (
          <div className="table-wrap project-table-wrap">
            <table className="table project-table">
              <thead>
                <tr>
                  <th>
                    <span className="project-th">
                      <FolderOpen size={13} />
                      Project
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <Filter size={13} />
                      Type
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <Hash size={13} />
                      Tasks
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <Activity size={13} />
                      State
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <Clock3 size={13} />
                      Updated
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <Calendar size={13} />
                      Created
                    </span>
                  </th>
                  <th>
                    <span className="project-th">
                      <SlidersHorizontal size={13} />
                      Actions
                    </span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {pagedProjects.map((project) => {
                  const workflowDef = getWorkflowDefinition(project.task_type);
                  const counts = project.task_counts;
                  const projectName = String(project.name || '').trim() || `Project ${String(project.id || '').slice(0, 8)}`;
                  const isEditingProjectName = editingProjectNameId === project.id;
                  const isSavingProjectName = savingProjectNameId === project.id;
                  const canEditProject = canEditProjectAccess(project);
                  const canRemoveProject = canDeleteProject(project, session?.userId || null);
                  const canShareProject = canManageProjectShares(project, session?.userId || null);
                  const hasProjectRuntime = counts.running > 0 || counts.queued > 0;
                  const accessLabel =
                    project.access_scope === 'project_share'
                      ? project.access_level === 'editor'
                        ? 'Shared project · Editor'
                        : 'Shared project · Viewer'
                      : project.access_scope === 'task_share'
                        ? project.access_level === 'editor'
                          ? 'Shared task · Editor'
                          : 'Shared task · Viewer'
                        : '';
                  return (
                    <tr key={project.id}>
                      <td className="project-col-name">
                        <div className="project-name-row">
                          <FolderOpen size={14} className="project-name-icon" />
                          {isEditingProjectName ? (
                            <input
                              className="project-name-input"
                              value={editingProjectNameValue}
                              onChange={(event) => setEditingProjectNameValue(event.target.value)}
                              onBlur={() => void saveProjectNameEdit(project.id, projectName)}
                              onKeyDown={(event) => {
                                if (event.key === 'Escape') {
                                  event.preventDefault();
                                  cancelProjectNameEdit();
                                  return;
                                }
                                if (event.key === 'Enter') {
                                  event.preventDefault();
                                  void saveProjectNameEdit(project.id, projectName);
                                }
                              }}
                              disabled={isSavingProjectName}
                              autoFocus
                            />
                          ) : (
                            <button
                              type="button"
                              className="project-name-edit-btn"
                              onClick={() => beginProjectNameEdit(project.id, projectName)}
                              disabled={!canEditProject || (Boolean(savingProjectNameId) && savingProjectNameId !== project.id)}
                              title={canEditProject ? 'Edit project name' : 'Shared projects are read-only'}
                            >
                              <span className="project-name-link">{projectName}</span>
                            </button>
                          )}
                        </div>
                        {isEditingProjectName && renameValidationError ? (
                          <div className="field-error" role="alert">{renameValidationError}</div>
                        ) : null}
                        {accessLabel ? <div className="muted project-row-summary clamp-1">{accessLabel}</div> : null}
                        {project.summary ? <div className="muted project-row-summary clamp-1">{project.summary}</div> : null}
                      </td>
                      <td>
                        <span className="badge workflow-badge">
                          {workflowIconMap[workflowDef.key]}
                          {workflowDef.shortTitle}
                        </span>
                      </td>
                      <td className="project-col-total">
                        <span className={`project-total-pill ${counts.total === 0 ? 'is-empty' : ''}`}>{counts.total}</span>
                      </td>
                      <td>
                        {counts.total === 0 ? (
                          <span className="project-state-empty">No tasks</span>
                        ) : (
                          <div className="project-state-overview">
                            <div className="project-state-pills">
                              {counts.running > 0 ? (
                                <span className="project-state-pill running" title={`Running ${counts.running}`}>
                                  <span className="project-state-pill-key">R</span>
                                  {counts.running}
                                </span>
                              ) : null}
                              {counts.success > 0 ? (
                                <span className="project-state-pill success" title={`Success ${counts.success}`}>
                                  <span className="project-state-pill-key">S</span>
                                  {counts.success}
                                </span>
                              ) : null}
                              {counts.failure > 0 ? (
                                <span className="project-state-pill failure" title={`Failure ${counts.failure}`}>
                                  <span className="project-state-pill-key">F</span>
                                  {counts.failure}
                                </span>
                              ) : null}
                              {counts.queued > 0 ? (
                                <span className="project-state-pill queued" title={`Queued ${counts.queued}`}>
                                  <span className="project-state-pill-key">Q</span>
                                  {counts.queued}
                                </span>
                              ) : null}
                              {counts.other > 0 ? (
                                <span className="project-state-pill other" title={`Other ${counts.other}`}>
                                  <span className="project-state-pill-key">O</span>
                                  {counts.other}
                                </span>
                              ) : null}
                            </div>
                          </div>
                        )}
                      </td>
                      <td className="project-col-time">{formatDateTime(project.updated_at)}</td>
                      <td className="project-col-time">{formatDateTime(project.created_at)}</td>
                      <td className="project-col-actions">
                        <div className="row gap-6 project-action-row">
                          <Link
                            className="btn btn-ghost btn-compact"
                            to={`/projects/${project.id}`}
                            title="Open project"
                            aria-label="Open project"
                          >
                            <ExternalLink size={14} />
                          </Link>
                          {hasProjectRuntime ? (
                            <button
                              type="button"
                              className="btn btn-ghost btn-compact project-cancel-btn"
                              onClick={() => void cancelProjectRuns(project)}
                              disabled={Boolean(cancellingProjectId) && cancellingProjectId !== project.id}
                              title={`Cancel ${counts.running + counts.queued} active task(s)`}
                              aria-label={`Cancel ${counts.running + counts.queued} active task(s)`}
                            >
                              <Square size={13} />
                            </button>
                          ) : null}
                          {canShareProject ? (
                            <button
                              type="button"
                              className="icon-btn"
                              onClick={() => setSharedProject(project)}
                              title="Share project"
                              aria-label="Share project"
                            >
                              <Share2 size={15} />
                            </button>
                          ) : null}
                          <button type="button"
                            className="icon-btn danger"
                            disabled={!canRemoveProject || Boolean(deletingProjectId)}
                            onClick={() => {
                              if (window.confirm(`Delete project "${project.name}"?`)) {
                                if (editingProjectNameId === project.id) {
                                  setEditingProjectNameId(null);
                                  setEditingProjectNameValue('');
                                }
                                handleDeleteProject(project.id);
                              }
                            }}
                            aria-busy={deletingProjectId === project.id}
                            title={canRemoveProject ? 'Delete project' : 'Only the project owner can delete this project'}
                          >
                            {deletingProjectId === project.id ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* mobile card list; CSS toggles visibility */}
        {!loading && pagedProjects.length > 0 ? (
          <div className="project-card-list" aria-label="Projects">
            {pagedProjects.map((project) => {
              const workflowDef = getWorkflowDefinition(project.task_type);
              const counts = project.task_counts;
              const projectName = String(project.name || '').trim() || `Project ${String(project.id || '').slice(0, 8)}`;
              const canRemoveProject = canDeleteProject(project, session?.userId || null);
              const hasProjectRuntime = counts.running > 0 || counts.queued > 0;
              return (
                <div className="project-card" key={project.id}>
                  <div className="project-card-head">
                    <Link className="project-card-name" to={`/projects/${project.id}`}>
                      <FolderOpen size={15} className="project-card-icon" />
                      <span>{projectName}</span>
                    </Link>
                    <span className="badge workflow-badge project-card-badge">
                      {workflowIconMap[workflowDef.key]}
                      {workflowDef.shortTitle}
                    </span>
                  </div>
                  <div className="project-card-meta">
                    {counts.total === 0 ? (
                      <span className="project-state-empty">No tasks</span>
                    ) : (
                      <span className="project-card-tasks">
                        {counts.success > 0 ? <span className="project-state-pill success"><span className="project-state-pill-key">S</span>{counts.success}</span> : null}
                        {counts.running > 0 ? <span className="project-state-pill running"><span className="project-state-pill-key">R</span>{counts.running}</span> : null}
                        {counts.queued > 0 ? <span className="project-state-pill queued"><span className="project-state-pill-key">Q</span>{counts.queued}</span> : null}
                        {counts.failure > 0 ? <span className="project-state-pill failure"><span className="project-state-pill-key">F</span>{counts.failure}</span> : null}
                        <span className="muted">· {counts.total} total</span>
                      </span>
                    )}
                    <span className="muted project-card-time">{formatDateTime(project.updated_at)}</span>
                  </div>
                  <div className="project-card-actions">
                    <Link className="btn btn-ghost btn-compact" to={`/projects/${project.id}`}>
                      <ExternalLink size={14} /> Open
                    </Link>
                    {hasProjectRuntime ? (
                      <button
                        type="button"
                        className="btn btn-ghost btn-compact"
                        onClick={() => void cancelProjectRuns(project)}
                        disabled={Boolean(cancellingProjectId) && cancellingProjectId !== project.id}
                      >
                        <Square size={13} /> Cancel runs
                      </button>
                    ) : null}
                    {canRemoveProject ? (
                      <button
                        type="button"
                        className="btn btn-ghost btn-compact danger"
                        onClick={() => {
                          if (window.confirm(`Delete project "${project.name}"?`)) {
                            handleDeleteProject(project.id);
                          }
                        }}
                        aria-busy={deletingProjectId === project.id}
                        disabled={Boolean(deletingProjectId)}
                      >
                        {deletingProjectId === project.id ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />} Delete
                      </button>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        ) : null}

        {!loading && filteredProjects.length > 0 && (
          <div className="project-pagination">
            <div className="project-pagination-info muted small">
              Page {currentPage} / {totalPages}
            </div>
            <div className="project-pagination-controls">
              <label className="project-page-size">
                <span className="muted small">Per page</span>
                <select
                  value={String(pageSize)}
                  onChange={(e) => setPageSize(Math.max(1, Number(e.target.value) || 12))}
                  aria-label="Projects per page"
                >
                  <option value="8">8</option>
                  <option value="12">12</option>
                  <option value="20">20</option>
                  <option value="50">50</option>
                </select>
              </label>
              <button type="button" className="btn btn-ghost btn-compact" disabled={currentPage <= 1} onClick={() => setPage(1)}>
                First
              </button>
              <button type="button" className="btn btn-ghost btn-compact" disabled={currentPage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                Prev
              </button>
              <button type="button"
                className="btn btn-ghost btn-compact"
                disabled={currentPage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </button>
              <button type="button" className="btn btn-ghost btn-compact" disabled={currentPage >= totalPages} onClick={() => setPage(totalPages)}>
                Last
              </button>
              <label className="project-page-size">
                <span className="muted small">Go to</span>
                <input
                  type="number"
                  min={1}
                  max={totalPages}
                  value={String(currentPage)}
                  onChange={(e) => jumpToPage(e.target.value)}
                  aria-label="Go to projects page"
                />
              </label>
            </div>
          </div>
        )}
      </section>

      {showCreate && (
        <div
          className="modal-mask"
          onClick={() => {
            setShowCreate(false);
            setCreateError(null);
          }}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            {...createDialogProps}
            aria-label="New Project"
          >
            <h2>New Project</h2>
            <div className="workflow-grid">
              {WORKFLOWS.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  className={`workflow-card ${workflow === item.key ? 'active' : ''}`}
                  onClick={() => setWorkflow(item.key)}
                >
                  <span className="workflow-card-icon">{workflowIconMap[item.key]}</span>
                  <span className="workflow-card-title">{item.title}</span>
                  <span className="workflow-card-desc">{item.description}</span>
                </button>
              ))}
            </div>

            <form className="form-grid" onSubmit={onCreate}>
              <Field label="Name (optional)">
                <input name="name" placeholder={fallbackName()} />
              </Field>
              <Field label="Summary (optional)">
                <textarea name="summary" rows={3} />
              </Field>

              {createError && <div className="alert error" role="alert">{createError}</div>}

              <div className="row gap-8 end">
                <button type="button" className="btn btn-ghost" onClick={() => setShowCreate(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={saving}>
                  {saving ? 'Creating...' : 'Create'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {session?.userId && sharedProject ? (
        <Suspense fallback={null}>
        <SharingModal
          open
          mode="project"
          projectId={sharedProject.id}
          projectName={sharedProject.name}
          currentUserId={session.userId}
          onClose={() => setSharedProject(null)}
        />
        </Suspense>
      ) : null}

      {copilotAvailable && session?.userId ? (
        <Suspense fallback={null}>
        <ProjectCopilotModal
          isOpen={copilotOpen}
          title="Copilot"
          subtitle={`Project list assistant · ${projects.length} project${projects.length === 1 ? "" : "s"} in view`}
          contextType="project_list"
          currentUserId={session.userId}
          currentUsername={session.username}
          contextPayload={{
            page: {
              contextType: 'project_list',
              visibleProjects: filteredProjects.length,
              activeFilterCount: [search, typeFilter, stateFilter, backendFilter, activityFilter, updatedWithinDays, minTaskCount].filter(
                (value) => value !== 'all' && String(value || '').trim() !== ''
              ).length
            },
            total_projects: projects.length,
            matched_projects: filteredProjects.length,
            summary: {
              allTaskStateCounts: summarizeProjectTaskStates(projects),
              matchedTaskStateCounts: summarizeProjectTaskStates(filteredProjects),
              allTypeCounts: countProjectsByField(projects, 'task_type'),
              matchedTypeCounts: countProjectsByField(filteredProjects, 'task_type'),
              allBackendCounts: countProjectsByField(projects, 'backend'),
              matchedBackendCounts: countProjectsByField(filteredProjects, 'backend'),
              activeProjects: projects.filter((project) => {
                const counts = project.task_counts || { queued: 0, running: 0 };
                return counts.queued > 0 || counts.running > 0 || project.task_state === 'QUEUED' || project.task_state === 'RUNNING';
              }).length,
              failedProjects: projects.filter((project) => (project.task_counts?.failure || 0) > 0).length,
              emptyProjects: projects.filter((project) => (project.task_counts?.total || 0) === 0).length
            },
            options: { backendOptions, workflowOptions: WORKFLOWS.map((item) => item.key) },
            filters: { search, typeFilter, stateFilter, sortBy, backendFilter, activityFilter, updatedWithinDays, minTaskCount },
            projects: filteredProjects.slice(0, 40).map((project) => ({
              id: project.id,
              name: project.name,
              task_type: project.task_type,
              backend: project.backend,
              task_counts: project.task_counts,
              updated_at: project.updated_at
            }))
          }}
          applyPlanAction={applyProjectCopilotAction}
          onOpen={() => setCopilotOpen(true)}
          onClose={() => setCopilotOpen(false)}
        />
        </Suspense>
      ) : null}

    </div>
  );
}
