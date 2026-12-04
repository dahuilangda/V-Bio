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
    isDownloadingResult: false,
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
    ...overrides
  };
}

describe('ProjectHeaderActions download menu trigger', () => {
  it('renders menu trigger with aria-haspopup when downloadable', () => {
    const html = renderToString(<ProjectHeaderActions {...headerProps()} />);
    expect(html).toContain('download-action');
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).toContain('aria-label="Download options"');
  });

  it('disables download trigger when no task result exists', () => {
    const html = renderToString(<ProjectHeaderActions {...headerProps({ canDownloadResult: false })} />);
    expect(html).toMatch(/aria-label="Download options"[^>]*disabled=""|disabled=""[^>]*aria-label="Download options"/);
  });

  it('shows busy indicator while downloading', () => {
    const html = renderToString(<ProjectHeaderActions {...headerProps({ isDownloadingResult: true })} />);
    expect(html).toContain('aria-label="Downloading"');
    expect(html).toContain('aria-busy="true"');
  });
});
