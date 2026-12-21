import { useEffect, useState } from 'react';
import { Navigate, useParams, useSearchParams } from 'react-router-dom';
import { findProjectTaskByTaskId } from '../api/supabase/tasks';
import { ProjectDetailWorkspacePage } from './projectDetail/ProjectDetailWorkspacePage';
import '../styles/project-detail.css';
import '../styles/project-workspaces.css';

function TaskLink({ projectId, taskId, tab }: { projectId: string; taskId: string; tab: string }) {
  const [destination, setDestination] = useState('');
  useEffect(() => {
    let active = true;
    const project = `/projects/${encodeURIComponent(projectId)}`;
    findProjectTaskByTaskId(taskId, projectId)
      .catch(() => null)
      .then((row) => {
        if (!active) return;
        const query = new URLSearchParams({ tab, task_row_id: row?.id || '' });
        setDestination(row ? `${project}?${query}` : `${project}/tasks`);
      });
    return () => { active = false; };
  }, [projectId, taskId, tab]);
  return destination ? <Navigate replace to={destination} /> : <p role="status">Opening task…</p>;
}

export function ProjectDetailPage() {
  const { projectId = '' } = useParams();
  const [query] = useSearchParams();
  const taskId = query.get('task_id');
  if (taskId && !query.has('task_row_id')) {
    const tab = query.get('tab') === 'components' ? 'components' : 'results';
    return <TaskLink key={taskId} projectId={projectId} taskId={taskId} tab={tab} />;
  }
  return <ProjectDetailWorkspacePage />;
}
