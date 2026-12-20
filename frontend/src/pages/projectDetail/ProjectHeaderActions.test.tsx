import { createRef } from 'react';
import { describe, expect, it } from 'vitest';
import { renderToString } from 'react-dom/server';
import { ProjectHeaderActions, type ProjectHeaderActionsProps } from './ProjectHeaderActions';

function headerProps(overrides: Partial<ProjectHeaderActionsProps> = {}): ProjectHeaderActionsProps {
  return {
    taskHistoryPath: '/projects/p1/tasks',
    onOpenTaskHistory: () => {},
    onDownloadResult: () => {},
    onDownloadWorkspace: () => {},
    canDownloadResult: true,
    isWorkspaceExportAvailable: true,
    saveDraftAction: () => {},
    isEditable: true,
    isSaving: false,
    hasUnsavedChanges: false,
    onReset: () => {},
    isLoading: false,
    isSubmitting: false,
    isRunSubmitting: false,
    runActionRef: createRef<HTMLDivElement>(),
    topRunButtonRef: createRef<HTMLButtonElement>(),
    runAction: () => {},
    isRunDisabled: false,
    runBlockedReason: '',
    workflowRunLabel: 'Run',
    isRunRedirecting: false,
    isRunMenuAllowed: false,
    isRunMenuOpen: false,
    onRestoreSavedDraft: () => {},
    onRunCurrentDraft: () => {},
    onRunMenuOpenChange: () => {},
    ...overrides
  };
}

function downloadTrigger(overrides: Partial<ProjectHeaderActionsProps> = {}): string {
  const html = renderToString(<ProjectHeaderActions {...headerProps(overrides)} />);
  const start = html.lastIndexOf('<button', html.indexOf('aria-label="Download'));
  return html.slice(start, html.indexOf('</button>', start));
}

describe('ProjectHeaderActions download trigger', () => {
  it('is an enabled menu trigger labelled Download', () => {
    const trigger = downloadTrigger();
    expect(trigger).toContain('aria-label="Download"');
    expect(trigger).not.toContain('chevron-down');
    expect(trigger).toContain('aria-haspopup="menu"');
    expect(trigger).toContain('aria-expanded="false"');
    expect(trigger).not.toContain('disabled');
  });

  it('is disabled when the task has no result', () => {
    expect(downloadTrigger({ canDownloadResult: false })).toContain('disabled=""');
  });

  it('stays enabled while a task runs, because the workspace item alone is gated', () => {
    expect(downloadTrigger({ isWorkspaceExportAvailable: false })).not.toContain('disabled');
  });

  it('reports a download in progress', () => {
    const trigger = downloadTrigger({ isDownloadingResult: true });
    expect(trigger).toContain('aria-label="Downloading…"');
    expect(trigger).toContain('aria-busy="true"');
    expect(trigger).toContain('disabled=""');
  });
});
